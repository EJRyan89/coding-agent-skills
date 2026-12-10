#!/usr/bin/env python3
"""Deterministic read-only audit engine for AI agent configuration.

Owned by the audit-ai-config skill. It needs the standard library and the
ejryan89-skill-core modules it imports, which deployment installs beside the skill. It
checks any repository, and checks the generated layout described in
references/generated-layout.md where a repository's own ai_config.py generator
produced one.

Usage:
    python audit_ai_config.py [--json | --relay] [--provenance] [--root <path>]

A --root holding `..` is taken by its text, each `..` dropping the name before it, before the repository's reader is
bound to it. An absolute one is read as written, as a shell's cd reads it. A relative one is first joined to the
process's working directory, which can differ from a shell's cd when the shell reached its directory through a link:
there the operating system's working directory has followed the link, so `../x` names the `x` beside where the link
leads, not the `x` beside the link that cd reaches. A stated limit; give an absolute path there.

With --relay the report is the plain lines the skill relays as printed: REPOSITORY, AUTHORITY, and SCOPE lines, the
RESULT and SUMMARY lines, and a tab-separated FINDING line for every ERROR and WARNING finding and every limitation
and layering INFO finding, its path and message as plain text on one line.

With --provenance the report also names, for each check its findings name, the guidance the check derives from, read
from references/provenance.json: a published page and the passage it rests on, or this source's decision.

The Markdown and relay reports state the result on one line, before the SUMMARY lines:

    RESULT COMPLIANT      compliant within statically verifiable scope
    RESULT ERRORS         one or more ERROR-level findings
    RESULT INCONCLUSIVE   ambiguous, unconfigured, or alternative authority

Exit status:
  0  RESULT COMPLIANT
  1  RESULT ERRORS or RESULT INCONCLUSIVE, or a last line FAILED <reason>, which names why there is no report
  2  a usage error
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import errno
import fnmatch
import functools
import hashlib
import re
import sys
import tomllib
import unicodedata
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass, field, replace
from itertools import accumulate, islice
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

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
from console import run_main
from dotnet_solution import FileRefused, lexical_absolute
from file_presence import NotAFile
from flat_text import LINE_UNSAFE, fact_line, flat_text, single_line
from folder_walk import LINKED, LOOP, NESTED_CHECKOUT, SKIPPED_FOLDERS, UNEXAMINED, UNLISTABLE
from frontmatter import (
    COMMENT,
    NESTED_KEY,
    SEQUENCE_ITEM,
    USER_ONLY_KEY,
    Frontmatter,
    FrontmatterError,
    is_delimiter,
    user_only_value,
)
from frontmatter import split as split_frontmatter
from hidden_comments import (
    COMMENT_CLOSER,
    COMMENT_OPENER,
    CONTAINER_MARKERS,
    HEADING_STAND_IN,
    HTML_TEXT,
    hidden_spans,
)
from markdown_literal import markdown_line
from markdown_sections import (
    BACKTICK_RUN,
    FENCE_RUN,
    LIST_MARKER,
    MAX_BLOCK_INDENT,
    PROSE_BLOCKS,
    THEMATIC_BREAK,
    ListItem,
    blocks,
    code_block_lines,
    document_headings,
    document_items,
    find_fences,
    is_blank,
    starts_heading,
    top_level_sections,
)
from module_assignments import assigned_names, sole_assignment
from path_containment import posix_within, resolved_path
from text_lines import line_index, line_starts, text_lines
from tree_reader import TreeReader
from typed_fields import FieldError, FieldReader

# Readers of code spans in the port of marked's inline lexer, which reads them as marked does, not as CommonMark does.
LANGUAGE_READER_ALLOWED = {
    "BLOCK_SKIP": (
        "is marked's own mask of code between single backticks, which its emphasis search skips; markdown_sections "
        "reads CommonMark's code spans, where marked's mask pairs backticks its own way"
    ),
}

# ---------------------------------------------------------------------------
# Finding model
# ---------------------------------------------------------------------------

# Every stat, listing, walk, and read of a path below the repository goes through its tree reader (`tree_reader`). The
# reads that do not, each with why.
TREE_READ_ALLOWED = {
    "examined_root": (
        "resolves, its links followed, the repository the user names, before a reader is bound to it, since it chooses "
        "the tree the reader is bound to",
        ("audit",),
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


@dataclass
class AuditResult:
    repository: str = ""
    authority: str = "unknown"
    scope_status: str = "not-applicable"
    findings: list[Finding] = field(default_factory=list)

    @property
    def result(self) -> str:
        """COMPLIANT, ERRORS, or INCONCLUSIVE; the report prints it as a RESULT line."""
        if self.authority in ("ambiguous", "unconfigured", "alternative"):
            return "INCONCLUSIVE"
        if any(f.severity == "ERROR" for f in self.findings):
            return "ERRORS"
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


def anything_at(root: Path, path: Path) -> bool:
    """`file_presence.is_there` of `path` through the root's reader, a path behind a link that leads out of the root
    answering as `file_at` answers."""
    if link_out(root, path) is not None:
        return True
    return tree_reader(root).there(path)


def found_file(root: Path, path: Path) -> bool:
    """Whether a regular file is at `path`, for a check that only names or counts what it finds. One whose stat fails,
    or something else in its place, is not found here: the inventory, or the check that reads the file, reports it as
    an ERROR, so the audit never passes by it, and Path.is_file, which raises the stat's error before Python 3.14 and
    answers False from it, is not asked."""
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
    """The entries of `directory`, or those `pattern` matches, sorted, never listing or naming one through a link
    that leads out of the root, which goes in `outside`, the directory's own link when it lies behind one; raises
    OSError when the directory cannot be listed. It lists with `file_presence.listed`, which raises there, where glob
    matches nothing, and leaves out the AppleDouble sidecars macOS writes beside a file on a FAT, exFAT, or SMB
    volume."""
    listing = Listing()
    if leaves_root(root, directory):
        listing.outside.append(outside_link(root, directory) or directory)
        return listing
    for path in tree_reader(root).listing(directory):
        if pattern is None or fnmatch.fnmatch(path.name, pattern):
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
    if not any(fnmatch.fnmatch(path_str, pat) for pat in MANIFEST_ALLOWED_PATHS):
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
# Check 1: Inventory
# ---------------------------------------------------------------------------

# Fixed and recursively discovered configuration files.
INVENTORY_FILES: list[str] = [
    "CLAUDE.md",
    ".claude/CLAUDE.md",
    "CLAUDE.local.md",
    ".claude/settings.json",
    "GEMINI.md",
    "REVIEW.md",
    ".codex/config.toml",
    ".codex/hooks.json",
    ".mcp.json",
    ".github/mcp.json",
    ".vscode/mcp.json",
    ".github/copilot-instructions.md",
    ".github/workflows/copilot-setup-steps.yml",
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
# The folders whose presence alone a check reads, as the scope a repository's files show reads .codex and .github; the
# inventory reports one it cannot examine, or a file in its place.
INVENTORY_FOLDERS: list[str] = [".codex", ".github"]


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
    for skill_dir in (".claude/skills", ".agents/skills", ".github/skills"):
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
            findings.append(_inventory_finding(skill_dir, f"Skills found: {', '.join(sorted(skills))}"))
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
            findings.append(_inventory_finding(agent_dir, f"Custom agent files found: {', '.join(sorted(agents))}"))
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
    found = [_inventory_finding(".claude/rules", f"Rules found: {', '.join(rules)}")] if rules else []
    return [*found, *unread_findings(root, walk), *skipped_folder_findings(root, walk)]


def _inventory_codex_folders(root: Path) -> list[Finding]:
    """Codex's custom agents and rules, the files directly in .codex/agents and .codex/rules its pages describe, and
    an ERROR for either folder that cannot be examined or listed, or has a file in its place, and for each entry in it
    that cannot be examined, which the Codex checks leave to it; the Codex checks report a link either listing skips."""
    findings: list[Finding] = []
    for folder, pattern, kind in ((".codex/agents", "*.toml", "Custom agents"), (".codex/rules", "*.rules", "Rules")):
        try:
            listing = _codex_files(root, folder, pattern)
        except OSError as error:
            findings.append(_unreadable_finding(root, root / folder, error))
            continue
        names = [path.name for path in listing.paths]
        if names:
            findings.append(_inventory_finding(folder, f"{kind} found: {', '.join(names)}"))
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
FrontmatterValue = str | list[str] | Nested
UNREADABLE_ENTRY = "Frontmatter must use key: value entries, block scalars, block lists, or nested mappings"


# The line walk is kept beside ejryan89-skill-core's frontmatter.py by decision
# (https://github.com/EJRyan89/coding-agent-skills/issues/27#issuecomment-6022293710): this audit is a lint policy that
# reports each frontmatter problem at its line number, which the shared reader does not give. The walk finds each
# entry's lines and hands quoted values, lists, continued scalars, and block scalars to the shared reader, so both read
# them alike. What the walk still reads itself: a one-line plain value, kept as written even where YAML would refuse
# it (references/known-limitations.md), and the two block scalar shapes the shared reader refuses rather than guess at
# for the deployer (an explicit indentation indicator, and a folded scalar with more-indented lines), which are valid
# YAML a repository's skills and agents may use.
def _frontmatter(root: Path, path: Path) -> tuple[dict[str, FrontmatterValue], list[Finding]]:
    """Read YAML frontmatter line by line without executing or loading YAML tags.

    A one-line plain value is kept as written, without the trailing comment YAML ends it at. A block scalar (| or >),
    a quoted value, a list, or a scalar continued on indented lines is read by ejryan89-skill-core's reader, a block
    scalar it refuses is read here as YAML reads it, and a nested mapping is accepted without reading its entries.
    """
    rel = path.as_posix()
    try:
        lines = text_lines(read_text(root, path))
    except (OSError, UnicodeError) as error:
        return {}, [Finding("ERROR", "copilot-config", rel, message=f"Could not read: {error}")]
    # A delimiter is judged as ejryan89-skill-core's reader and YAML judge one: `---` and spaces or tabs alone.
    try:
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
        # YAML reads a line as a comment only where its `#` follows spaces and tabs.
        if not line.strip() or line.lstrip(" \t").startswith("#"):
            continue
        match = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):[ \t]*(.*?)[ \t]*$", line)
        if not match:
            findings.append(Finding("ERROR", "copilot-config", rel, number, UNREADABLE_ENTRY))
            continue
        key, inline = match.groups()
        inline = _without_comment(inline)
        value: FrontmatterValue
        header = BLOCK_SCALAR_HEADER.fullmatch(inline)
        if header:
            body = _block_scalar_lines(lines[index:end], header)
            value = _block_scalar(key, inline, body, header)
        else:
            body = _entry_lines(lines[index:end], listed=not inline)
            value, problem = _entry_value(key, inline, body)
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
        elif line.strip() and not line.startswith("#"):
            break
    return lines[:count]


def _indentation(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _entry_value(key: str, inline: str, body: list[str]) -> tuple[FrontmatterValue, tuple[int, str] | None]:
    """An entry's value, and the offset from its key line and the message of the problem that makes it an ERROR."""
    content = [
        (offset, line)
        for offset, line in enumerate(body, start=1)
        if line.strip() and not line.lstrip(" \t").startswith("#")
    ]
    if not content and (not inline or inline[0] not in "\"'["):
        return inline, None
    if not inline:
        first = content[0][1]
        indent = _indentation(first)
        if SEQUENCE_ITEM.match(first.strip()):
            for offset, line in content:
                if _indentation(line) < indent or (
                    _indentation(line) == indent and not SEQUENCE_ITEM.match(line.strip())
                ):
                    return NESTED, (offset, UNREADABLE_ENTRY)
            if any(_indentation(line) > indent or NESTED_KEY.match(line.strip()[1:].strip()) for _, line in content):
                return NESTED, None
        elif NESTED_KEY.match(first.strip()):
            stray = next((offset for offset, line in content if _indentation(line) < indent), None)
            return NESTED, (stray, UNREADABLE_ENTRY) if stray else None
    try:
        value = Frontmatter([f"{key}: {inline}", *(line for _, line in content)]).value(key)
    except FrontmatterError as error:
        if inline.startswith("[") and not content:
            # Kept as text, as Claude Code reads an argument-hint such as [pr-number] [priority].
            return inline, None
        return inline or NESTED, (0, f"Frontmatter entry cannot be read as YAML: {error}")
    return ("" if value is None else value), None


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
        if line.strip():
            return len(line) - len(line.lstrip(" "))
    return 0


def _block_scalar_lines(lines: list[str], header: re.Match[str]) -> list[str]:
    """The lines a block scalar spans: blank lines and lines indented at least as far as its content."""
    indent = _block_scalar_indent(lines, header)
    body: list[str] = []
    if indent == 0:
        return body
    for line in lines:
        if line.strip() and not line.startswith(" " * indent):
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
    content = [line[indent:] if line.strip() else "" for line in body]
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


def check_copilot_configuration(root: Path, manifest: dict[str, Any]) -> list[Finding]:
    """Statically validate Copilot-discovered repository skills and agents."""
    findings: list[Finding] = []
    manifest_paths = {
        artifact["path"]
        for artifact in manifest.get("artifacts", [])
        if isinstance(artifact, dict) and isinstance(artifact.get("path"), str)
    }
    for skill_dir in (".github/skills", ".claude/skills", ".agents/skills"):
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
                findings.extend(_provenance(root, path, "skill", manifest_paths))
            else:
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
            findings.extend(_provenance(root, path, "agent", manifest_paths))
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
    text = read_text_or_none(root, path)  # _validate_skill reports a skill it cannot read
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
    lines = text_lines(text)
    try:
        parts = split_frontmatter(lines)
    except FrontmatterError:
        return []
    return lines if parts is None else lines[parts[1] :]


def _codex_skill_rules(path: Path, root: Path, rel: str, values: dict[str, FrontmatterValue]) -> list[Finding]:
    """A skill Codex reads from .agents/skills: whether a user-only skill keeps Codex from invoking it, and whether a
    shim says what the .claude/skills skill it stands for says, and whether its name matches its folder, as the Agent
    Skills specification Codex builds on requires."""
    findings: list[Finding] = []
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


POLICY_BLOCK = re.compile(r"^policy:[ \t]*(?:#.*)?\n((?:[ \t]+.*(?:\n|$)|[ \t]*(?:\n|$))*)", re.MULTILINE)
POLICY_FLOW = re.compile(r"^policy:[ \t]*\{([^}]*)\}", re.MULTILINE)
IMPLICIT_FALSE = re.compile(r"(?:^|[\s,{])allow_implicit_invocation:[ \t]*false\b", re.MULTILINE)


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
    blocks = [match.group(1) for match in (*POLICY_BLOCK.finditer(text), *POLICY_FLOW.finditer(text))]
    return not any(IMPLICIT_FALSE.search(block) for block in blocks), None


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
    tools = values.get("tools")
    granted = ", ".join(tools) if isinstance(tools, list) else tools if isinstance(tools, str) and tools else None
    hooks = "its own hooks" if "hooks" in values else "no hooks of its own"
    model = _text(values, "model") or "the default model"
    return [
        Finding(
            "INFO",
            "claude-agent",
            rel,
            message=f"Claude Code agent '{name}': tools {granted or 'every tool (inherited)'}; {model}; {hooks}",
        )
    ]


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


def derive_file_scope(root: Path) -> dict[str, list[str]]:
    """The runtimes and surfaces the repository's own files show it serves, for a repository without a manifest or a
    recognized generator: check 3 of references/audit-policy.md.

    Claude Code by a CLAUDE.md where its memory page reads one, or by a root AGENTS.md, which the page has it read in
    place of a CLAUDE.md while no CLAUDE.local.md is present; Codex by a root AGENTS.md or AGENTS.override.md, a .codex
    folder, or skills under .agents/skills; and Copilot CLI and app and code review by a .github folder, since a
    repository hosted on GitHub has its CLAUDE.md and AGENTS.md read by them without any setting of its own. The cloud
    agent needs its setup workflow.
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
    if found_folder(root, root / ".github"):
        surfaces.extend(("copilot_cli", "code_review"))
        if found_file(root, root / ".github/workflows/copilot-setup-steps.yml"):
            surfaces.append("cloud_agent")
    return {"runtimes": runtimes, "surfaces": surfaces} if runtimes or surfaces else {}


def _file_scope_finding(scope: dict[str, list[str]]) -> tuple[str, Finding]:
    """The scope status a repository without a manifest or generator gets, and the INFO finding naming its scope."""
    if not scope:
        return "no-declared-scope", Finding(
            "INFO",
            "scope",
            message=(
                "No AI-config manifest or recognized generator declares target runtimes or surfaces, and no file "
                "shows one; target-specific checks were not run"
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
        # With no manifest there is no editable scope that could narrow checks: the repository's files show the
        # runtimes and surfaces it serves, or, when they show none, say what was skipped.
        scope = derive_file_scope(root)
        status, finding = _file_scope_finding(scope)
        findings.append(finding)
        if "claude" in scope.get("runtimes", ()) and not _has_claude_md(root):
            findings.append(
                Finding(
                    "INFO",
                    "scope",
                    CLAUDE_AGENTS_MD,
                    message=f"Claude Code reads {CLAUDE_AGENTS_MD} as the project's instructions, since no CLAUDE.md "
                    f"is present, from {CLAUDE_AGENTS_MD_SINCE} on and while no CLAUDE.local.md is; an earlier Claude "
                    "Code reads no project instructions here",
                )
            )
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
        for field, expected in derived.items():
            actual = manifest.get(field)
            if actual != expected:
                findings.append(
                    Finding(
                        "ERROR",
                        "scope",
                        ".github/ai-config-manifest.json",
                        message=f"Manifest {field} differs from independently derived generator scope",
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
# Check 2: Authority classification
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


def claude_md_text(root: Path) -> tuple[str, str] | None:
    """The first CLAUDE.md Claude Code reads, as a path, and the text of every one it reads, or None when there is
    none it can read; the inventory reports one it cannot read or examine as an ERROR."""
    found = [(name, read_text_or_none(root, root / name)) for name in CLAUDE_MD_FILES if found_file(root, root / name)]
    texts = [text for _, text in found if text is not None]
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
# Check 3: Parity validation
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
        lines = text_lines(read_text(root, canonical))
    except (OSError, UnicodeError):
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
# Check 4: Orphan detection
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
# Check 5: MCP configuration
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


def read_mcp_json(root: Path, rel_path: str) -> tuple[dict[str, Any], list[Finding]]:
    """Parse one of MCP_JSON_FILES with full type guards. Returns (servers, findings)."""
    path = root / rel_path
    wrapper_key = MCP_JSON_FILES[rel_path]
    findings: list[Finding] = []
    try:
        if not file_at(root, path):
            return {}, findings
        data = json_reader.loads(read_text(root, path))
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


def server_problem(name: str, entry: dict[str, Any], *, claude_code: bool) -> str | None:
    """Why a server entry never loads, or None. Every file needs a command or a url; in .mcp.json, which Claude Code
    reads, also each shape its MCP page says it skips."""
    kind = declared_type(entry)
    if claude_code and kind == "sdk":
        return (
            f"Server '{name}': declares type 'sdk', which only an SDK host application can register, "
            "so Claude Code skips it"
        )
    has_command = isinstance(entry.get("command"), str) and entry["command"].strip()
    has_url = isinstance(entry.get("url"), str) and entry["url"].strip()
    if not has_command and not has_url:
        return f"Server '{name}': must have 'command' (STDIO/local) or 'url' (HTTP/SSE)"
    if not claude_code:
        return None
    if kind is None and not has_command:
        return (
            f"Server '{name}': has a 'url' but no 'type', which Claude Code reads as stdio and skips; "
            'add "type": "http" (or "sse" / "ws") to this entry'
        )
    if name in CLAUDE_CODE_RESERVED_SERVER_NAMES:
        return f"Server '{name}': Claude Code reserves this name for a built-in server and skips it; rename it"
    return None


def _check_duplicate_mcp_names(
    mcp_servers: dict[str, Any],
    github_mcp_servers: dict[str, Any],
) -> list[Finding]:
    """A .github/mcp.json server that .mcp.json also names is unreachable."""
    return [
        Finding(
            severity="ERROR",
            check="mcp",
            path=".github/mcp.json",
            message=f"Duplicate server name '{dup}' — .mcp.json takes "
            "precedence, making .github/mcp.json entry unreachable",
        )
        for dup in sorted(set(mcp_servers) & set(github_mcp_servers))
    ]


CODEX_CONFIG = ".codex/config.toml"


def _read_codex_mcp(root: Path) -> tuple[dict[str, dict[str, Any]], list[Finding]]:
    """Read the table-valued mcp_servers entries of .codex/config.toml, reporting what is not a table as
    read_mcp_json reports what is not an object. The handshake reads Codex servers through this too."""
    rel = CODEX_CONFIG
    path = root / rel
    try:
        if not file_at(root, path):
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
        return {name: server for name, server in servers.items() if isinstance(server, dict)}, findings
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
        if isinstance(server, dict) and server.get("tools") is not None and server.get("tools") != ["*"]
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
    findings.extend(_check_duplicate_mcp_names(mcp_servers, github_mcp_servers))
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
# Check 6: Instruction layering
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


def _codex_choice(root: Path, directory: Path, fallbacks: list[str]) -> tuple[str, bool] | None:
    """The file Codex chooses in `directory`, and whether it holds text, or None when it chooses none.

    Codex takes the first of its instruction files and fallbacks that exists and skips it, without trying the next,
    when it holds only whitespace; it reads bytes, so no file is undecodable to it. A file this audit must not read, one
    behind a link that leads out of the root or one it cannot open, counts as holding text.
    """
    for name in (*CODEX_INSTRUCTION_FILES, *fallbacks):
        candidate = directory / name
        try:
            if not file_at(root, candidate):
                continue
            return name, bool(read_bytes(root, candidate).decode("utf-8", "replace").strip())
        except NotAFile as error:
            if error.errno == errno.EISDIR:
                continue  # a folder by the name holds no instructions, so the next name is tried
            return name, True
        except OSError:
            return name, True
    return None


def _codex_layering_finding(severity: str, message: str, path: str | None = None) -> list[Finding]:
    return [Finding(severity=severity, check="layering", path=path, message=message)]


def _layering_codex(root: Path, sources: InstructionSources) -> list[Finding]:
    """The root file Codex loads, whether CLAUDE.md reaches it through that file, and whether Codex reads it whole."""
    choice = _codex_choice(root, root, _codex_fallback_filenames(root))
    findings = _codex_root_selection(sources, choice)
    if choice is not None and choice[1]:
        findings.extend(_codex_size(root, choice[0]))
    return findings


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


def _codex_root_selection(sources: InstructionSources, choice: tuple[str, bool] | None) -> list[Finding]:
    """The root file Codex chooses, and whether CLAUDE.md reaches it through that file."""
    if choice is None:
        if sources.claude_md:
            return _codex_layering_finding(
                "WARNING",
                f"Codex: no AGENTS.md, and .codex/config.toml does not name CLAUDE.md in {CODEX_FALLBACK_SETTING}"
                " — Codex loads CLAUDE.md only when a user's own configuration names it",
            )
        return _codex_layering_finding(
            "ERROR", "Codex: no AGENTS.override.md, AGENTS.md, or CLAUDE.md — no instructions available"
        )
    name, holds_text = choice
    if name == "AGENTS.override.md" and sources.agents_md and sources.agents_redirects:
        return _codex_layering_finding(
            "ERROR",
            "AGENTS.override.md masks the generated AGENTS.md adapter"
            " — Codex will not load CLAUDE.md through the adapter",
            name,
        )
    if not holds_text:
        return _codex_layering_finding(
            "ERROR",
            f"Codex: the root {name} is empty — Codex chooses it, skips it, and loads no root instructions",
            name,
        )
    if name == "AGENTS.override.md":
        return _codex_layering_finding(
            "ERROR",
            "AGENTS.override.md masks CLAUDE.md — Codex loads the root override instead of AGENTS.md or a fallback",
            name,
        )
    if name == "AGENTS.md" and sources.agents_redirects:
        return _codex_layering_finding("INFO", "Codex: AGENTS.md adapter redirects to CLAUDE.md")
    if name == "AGENTS.md":
        return _codex_layering_finding(
            "WARNING", "Codex: non-redirecting AGENTS.md — CLAUDE.md not loaded through adapter"
        )
    if name == "CLAUDE.md":
        return _codex_layering_finding(
            "INFO", f"Codex: no AGENTS.md, CLAUDE.md loaded as a {CODEX_FALLBACK_SETTING} entry in .codex/config.toml"
        )
    return _codex_layering_finding(
        "WARNING",
        f"Codex: no AGENTS.md, {name} loaded as a {CODEX_FALLBACK_SETTING} entry in .codex/config.toml"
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
    if not (sources.agents_md and sources.agents_redirects):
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


def _layering_copilot_cli(sources: InstructionSources) -> list[Finding]:
    """The instruction files Copilot CLI and the Copilot app load: its command reference reads the rules under
    .claude/rules the way it reads .github/instructions."""
    effective = [
        name
        for name, present in (
            ("CLAUDE.md", sources.claude_md),
            (".claude/CLAUDE.md", sources.dot_claude_md),
            ("AGENTS.md", sources.agents_md),
            (".github/copilot-instructions.md", sources.copilot_instructions),
            ("GEMINI.md", sources.gemini_md),
            (".github/instructions", sources.path_instructions),
            (CLAUDE_RULES, sources.claude_rules),
        )
        if present
    ]
    if effective:
        first = Finding(
            severity="INFO",
            check="layering",
            message=f"Copilot CLI/app: effective sources: {', '.join(effective)}",
        )
    else:
        first = Finding(severity="ERROR", check="layering", message="Copilot CLI/app: no instruction sources available")
    return [
        first,
        Finding(
            severity="WARNING",
            check="layering",
            message="Copilot CLI/app folder trust status cannot be determined "
            "statically — .mcp.json silently skipped in untrusted directories",
        ),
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


def _cloud_agent_selection(sources: InstructionSources) -> Finding:
    """The one root instruction file the cloud agent selects."""
    if sources.agents_md and sources.agents_redirects:
        return Finding(
            severity="INFO", check="layering", message="Cloud agent: AGENTS.md adapter redirects to CLAUDE.md"
        )
    if sources.agents_md:
        return Finding(
            severity="INFO",
            check="layering",
            message="Cloud agent: non-redirecting AGENTS.md — CLAUDE.md not loaded directly",
        )
    if sources.claude_md:
        return Finding(
            severity="INFO", check="layering", message="Cloud agent: no AGENTS.md, CLAUDE.md selected directly"
        )
    if sources.gemini_md:
        return Finding(
            severity="INFO",
            check="layering",
            message="Cloud agent: no AGENTS.md or CLAUDE.md, GEMINI.md selected as alternative",
        )
    return Finding(
        severity="ERROR",
        check="layering",
        message="Cloud agent: no AGENTS.md, CLAUDE.md, or GEMINI.md — no instructions available",
    )


def _layering_cloud_agent(root: Path, sources: InstructionSources) -> list[Finding]:
    """The cloud agent's root selection, and the nested AGENTS.md files that supersede the root adapter."""
    findings = [_cloud_agent_selection(sources)]
    if sources.agents_md and sources.agents_redirects:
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


def _layering_code_review(root: Path, sources: InstructionSources) -> list[Finding]:
    """Code review reads a root AGENTS.md, CLAUDE.md, GEMINI.md, REVIEW.md, copilot-instructions, and path-specific
    instructions from the pull request's head branch, so a redirect-only AGENTS.md adds nothing of its own but the
    CLAUDE.md it names is read directly."""
    review_sources = [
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
    if review_sources:
        first = Finding(
            severity="INFO",
            check="layering",
            message=f"Code review: effective sources: {', '.join(review_sources)}",
        )
    else:
        first = Finding(
            severity="ERROR",
            check="layering",
            message="Code review: no project instructions it can read — no CLAUDE.md, GEMINI.md, REVIEW.md, "
            "or Copilot instructions, and AGENTS.md "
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


def check_instruction_layering(
    root: Path,
    manifest: dict[str, Any],
) -> list[Finding]:
    surfaces = set(manifest.get("surfaces", []))
    sources = _instruction_sources(root)
    findings: list[Finding] = []
    if "codex" in set(manifest.get("runtimes", [])):
        findings.extend(_layering_codex(root, sources))
        findings.extend(_nested_codex_instructions(root, sources))
    if {"copilot_cli", "copilot_app"} & surfaces:
        findings.extend(_layering_copilot_cli(sources))
    if "jetbrains" in surfaces:
        findings.extend(_layering_jetbrains(sources))
    if "cloud_agent" in surfaces:
        findings.extend(_layering_cloud_agent(root, sources))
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
    `{"hooks": {"<event>": [{"matcher": ..., "hooks": [{"type": ..., "timeout": ...}]}]}}`."""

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
        {"UserPromptSubmit", "PreModelSwitch", "PostModelSwitch", "MessageDisplay", "SessionEnd"}
    ),
    timeout_limits={},
    long_timeout_types=frozenset({"command", "http", "mcp_tool"}),
    on_failure=True,
    guard_events=frozenset(),
)
ON_FAILURE_VALUES = ("continue", "block")
# The hooks page: "set "onFailure": "block" on a command, http, or mcp_tool hook"; mcp_tool from Claude Code v2.1.328.
ON_FAILURE_TYPES = ("command", "http", "mcp_tool")


def check_claude_code(root: Path) -> list[Finding]:
    """Claude Code's project configuration: the shared settings and their hooks, the CLAUDE.md files and rules its
    memory page loads, and their @path imports."""
    return [*_claude_settings(root), *_claude_memory(root), *_claude_rules(root)]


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
                f"The shared settings set {', '.join(f'permissions.{key}' for key in set_keys)} for everyone who "
                "opens the repository",
            )
        )
    return findings


def hook_problems(rules: HookRules, hooks: Any) -> list[tuple[str, str]]:
    """The severity and message of each problem in a hooks configuration, read as `rules`' runtime reads it: an event
    it does not know, a handler it cannot run, and a handler that leaves its timeout to the long default."""
    if hooks is None:
        return []
    if not isinstance(hooks, dict):
        return [("ERROR", "'hooks' must be an object mapping event names to matcher groups")]
    problems: list[tuple[str, str]] = []
    for event, groups in hooks.items():
        if event not in rules.events:
            problems.append(("ERROR", f"Hook event '{event}' is not one {rules.runtime} knows, so its hooks never run"))
            continue
        if not isinstance(groups, list):
            problems.append(("ERROR", f"Hook event '{event}': must be a list of matcher groups"))
            continue
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list):
                problems.append(("ERROR", f"Hook event '{event}': each matcher group needs a 'hooks' list"))
                continue
            # A matcher that is not text matches no tool the runtime names, so its hooks never run.
            if not isinstance(group.get("matcher", ""), str):
                problems.append(("ERROR", f"Hook event '{event}': a matcher must be text naming the tools it matches"))
            for handler in handlers:
                problems.extend(_hook_handler_problems(rules, event, handler))
    return problems


def _positive_seconds(value: object) -> bool:
    """Whether a hook's timeout is a positive number of seconds: finite, as a TOML `inf` or `nan` is not, and never a
    boolean."""
    try:
        return FIELDS.number(value, "timeout") > 0
    except FieldError:
        return False


def _hook_handler_problems(rules: HookRules, event: str, handler: Any) -> list[tuple[str, str]]:
    """The severity and message of each problem one hook handler has."""
    if not isinstance(handler, dict):
        return [("ERROR", f"Hook on '{event}': each handler must be an object")]
    kind = handler.get("type")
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
    if handler.get("async") is True and event in rules.guard_events:
        problems.append(
            (
                "WARNING",
                f"Hook on '{event}' runs in the background (async), so it cannot block or control the operation; "
                "a guard must run synchronously",
            )
        )
    timeout = handler.get("timeout")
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
        problems.append(("ERROR", f"Hook on '{event}': timeout must be a positive number of seconds"))
    elif event in rules.timeout_limits and FIELDS.number(timeout, "timeout") > rules.timeout_limits[event]:
        problems.append(
            (
                "WARNING",
                f"Hook on '{event}' sets a timeout of {timeout} seconds, over the {rules.timeout_limits[event]} "
                f"seconds {rules.runtime} supports for {event} hooks",
            )
        )
    on_failure = handler.get("onFailure")
    if rules.on_failure and on_failure is not None:
        if kind not in ON_FAILURE_TYPES:
            kinds = f"{', '.join(ON_FAILURE_TYPES[:-1])}, and {ON_FAILURE_TYPES[-1]}"
            problems.append(("ERROR", f"Hook on '{event}': onFailure applies to {kinds} hooks only"))
        elif on_failure not in ON_FAILURE_VALUES:
            problems.append(("ERROR", f"Hook on '{event}': onFailure must be 'continue' or 'block'"))
    return problems


# An @path import outside code and HTML: a path the memory page resolves relative to the file holding it. Claude
# Code's own reader lexes the file as marked does with GitHub's extensions off, so ~ is plain text to it, and scans
# each text token, code and code spans skipped, and a list item's text token as its raw text too; of an HTML token it
# reads only one whose raw text, trimmed at its start, starts with <!-- and holds -->, and of that only what is left
# once its comments are taken out, and it skips every other HTML token (read_claude_imports). In each text token it
# scans as RAW_IMPORT does: an import starts where its token starts or after whitespace, and its path runs to the
# first space a backslash does not escape, to a backslash before anything else, or to its token's end. It drops what
# follows a #, turns each "\ " into a space, and loads the path only when IMPORT_START matches it: ./, ~/, or / with
# more after it, or an ASCII letter, digit, ".", "_", or "-". Where each text token starts and ends this reader takes
# from its port of marked's inline lexer (_InlineLexer). JavaScript's \s, which JS_SPACE spells, is not Python's: it
# holds U+FEFF and not U+001C to U+001F.
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
IMPORT_START = re.compile(r"~/|/.|[a-zA-Z0-9._-]")
# The start of an HTML block other than a comment's, after the blockquote and list item markers that hold it, as
# CommonMark starts one, each with what ends it (`_html_block_lines`): a <script>, <pre>, <style>, or <textarea> runs
# to the line closing it, a processing instruction to ?>, a declaration to >, and CDATA to ]]>; a block-level tag, or
# a line holding one whole open or closing tag of another name, runs to the next blank line. The last cannot interrupt
# a paragraph, so it starts a block only where none is open: after a blank line, a code block's line, or at the file's
# start, and, at a line no blockquote or list item holds by either reading, after another HTML block's last line, a
# block-level comment's, an ATX heading, a setext heading's underline, or a thematic break (`_block_ends`). There the
# tag is read only as Claude Code's lexer reads one (CLAUDE_LONE_TAG). The limits: a block is not ended where the
# blockquote or list item that holds it ends first, so a line after it is read as the block's; a line four or more
# columns in that continues a paragraph is read as starting a block when it opens with a block-level tag, as
# "Text\n    <div>" does, where CommonMark reads text; and a tag's attributes are read as anything up to its > but < and
# >, so a quoted attribute value holding either is not read as part of one tag. An import on a line read as the
# block's where it is text is reported as inside HTML, and one on a line read as text where it is the block's is named
# as loading, so neither is passed over. A fence-like line a block holds is the block's, so it opens no code block
# (`_html_and_code`).
HTML_RAW_NAMES = "pre|script|style|textarea"
HTML_BLOCK_NAMES = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|"
    "fieldset|figcaption|figure|footer|form|frame|frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|"
    "main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|"
    "title|tr|track|ul"
)
HTML_BLOCK_STARTS = (
    (
        re.compile(rf"{CONTAINER_MARKERS}<(?:{HTML_RAW_NAMES})(?:[ \t>]|$)", re.IGNORECASE),
        re.compile(rf"</(?:{HTML_RAW_NAMES})>", re.IGNORECASE),
        True,
    ),
    (re.compile(rf"{CONTAINER_MARKERS}<\?"), re.compile(r"\?>"), True),
    (re.compile(rf"{CONTAINER_MARKERS}<![A-Za-z]"), re.compile(">"), True),
    (re.compile(rf"{CONTAINER_MARKERS}<!\[CDATA\["), re.compile(r"\]\]>"), True),
    (re.compile(rf"{CONTAINER_MARKERS}</?(?:{HTML_BLOCK_NAMES})(?:[ \t>]|/>|$)", re.IGNORECASE), None, True),
    (
        re.compile(
            rf"{CONTAINER_MARKERS}(?:<(?!(?:{HTML_RAW_NAMES})\b)[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>"
            r"|</[A-Za-z][A-Za-z0-9-]*\s*>)[ \t]*$",
            re.IGNORECASE,
        ),
        None,
        False,
    ),
)
# A tag alone on its line, up to three spaces in, as Claude Code's lexer starts an HTML block at one, where only that
# lexer is read: right after a heading, a thematic break, or other HTML (`_html_block_lines`). Unlike CommonMark, it
# starts none at a closing tag of a raw name, at a name a raw one opens, as <prefix>, or at a tab inside an open tag;
# an attribute follows spaces, and a quoted value may hold < and >.
HTML_ATTRIBUTE = rf""" +[A-Za-z:_][A-Za-z0-9_.:-]*(?: *= *"[^"\n]*"| *= *'[^'\n]*'| *= *[^{JS_SPACE}"'=<>`]+)?"""
CLAUDE_LONE_TAG = re.compile(
    rf"[ ]{{0,3}}(?:<(?!{HTML_RAW_NAMES})[A-Za-z][A-Za-z0-9_-]*(?:{HTML_ATTRIBUTE})* */?>"
    rf"|</(?!{HTML_RAW_NAMES})[A-Za-z][A-Za-z0-9_-]*[{JS_SPACE}]*>)[ \t]*$",
    re.IGNORECASE,
)
# What may stand before a block-level comment's <!-- on its line, read with each tab advancing to CommonMark's next
# stop of TAB_STOP columns: up to three spaces, then blockquote markers, each with up to four spaces after it, its one
# optional space and up to three of indentation, and list item markers, each with the one to four spaces that set where
# its item's text starts. A <!-- further in continues a paragraph or is indented code. After a line that is not blank,
# where the <!-- may interrupt a paragraph, what stands before it is read as written, tabs unexpanded: it stands at the
# start of what holds it, with no indentation of its own, since Claude Code's lexer lets no indented <!-- interrupt one
# where CommonMark does, and a list item marker is a bullet or the number 1 with no leading zero, followed by spaces,
# never a tab, since Claude Code's lexer lets no other start a list item that interrupts a paragraph. Such a <!--
# opens no block when a later line up to its --> is one a setext heading's underline could be (SETEXT_UNDERLINE), since
# Claude Code's lexer then reads the paragraph, the <!-- with it, as a heading's text. Either way a <!-- read as within
# a line though it opens a block, as one after "2." that continues a list, is reported as unknown, more rather than
# less.
TAB_STOP = 4
BLOCK_COMMENT_PREFIX = re.compile(rf"[ ]{{0,3}}(?:>[ ]{{0,4}}|{LIST_MARKER}[ ]{{1,4}})*")
CLAUDE_INTERRUPTING_MARKER = r"(?:[-+*]|1[.)])"
INTERRUPTING_COMMENT_PREFIX = re.compile(
    rf"(?:[ ]{{0,3}}(?:>[ ]{{0,4}}|{CLAUDE_INTERRUPTING_MARKER}[ ]{{1,4}})*"
    rf"(?:>[ ]?|{CLAUDE_INTERRUPTING_MARKER}[ ]{{1,4}}))?"
)
# A line a setext heading's underline could be, after any blockquote markers and indentation, read broadly, but with
# spaces and tabs only around its run: a character Python reads as whitespace and JavaScript does not, as U+001C, is
# text to Claude Code's lexer.
SETEXT_UNDERLINE = re.compile(r"[ \t>]*(?:=+|-+)[ \t]*")
# A blockquote marker that keeps a block-level comment's later line inside the blockquote holding the comment.
QUOTE_CONTINUATION = re.compile(r"[ ]{0,3}>[ ]?")
# What stands before a line's heading or thematic break that may end a paragraph, read as Claude Code's lexer reads
# it (`_block_ends`): blockquote and list item markers, then up to three spaces. After a paragraph's line, a list item
# opens there only at a marker that may interrupt one, a bullet or the number 1.
BLOCK_END_PREFIX = re.compile(r"(?:[ ]{0,3}(?:>|(?:[-+*]|\d{1,9}[.)])(?=[ \t]|$))[ \t]?)*[ ]{0,3}")
INTERRUPTING_END_PREFIX = re.compile(r"(?:[ ]{0,3}(?:>|(?:[-+*]|1[.)])(?=[ \t]|$))[ \t]?)*[ ]{0,3}")
QUOTE_PREFIX = re.compile(r"(?:[ ]{0,3}>[ ]?)*")
BREAK_RUN = re.compile(r"(?:(?:-[ \t]*){3,}|(?:_[ \t]*){3,}|(?:\*[ \t]*){3,})")
UNDERLINE_RUN = re.compile(r"(?:=+|-+)[ \t]*")
# A line opening with < after up to three spaces and no marker, the only line where a lone tag's block may start right
# after a heading, a thematic break, or other HTML (`_html_and_code`).
TAG_LINE = re.compile(r"[ ]{0,3}<")
# How many readings `_html_and_code` takes at most; past it, what the last has not settled is named as unknown.
READING_LIMIT = 8
# A path ending in one of these is read with it, as Claude Code reads it, which the missing-import WARNING says.
IMPORT_TRAILING_PUNCTUATION = re.compile(r"[^\w/-]$")


# Claude Code's own scan of a text token, and of a list item's text token, which it reads raw (read_claude_imports):
# an @ at the start of what it scans or after a JavaScript space, its path running to the first space a backslash does
# not escape or to a backslash before anything else.
RAW_IMPORT = re.compile(rf"(?:^|(?<=[{JS_SPACE}]))@((?:[^{JS_SPACE}\\]|\\ )+)")
# Where an import may start when a unit is read past its budget (`_unsure_reading`): an @ after no letter or digit.
ANY_IMPORT = re.compile(rf"(?<![^\W_])@((?:[^{JS_SPACE}\\]|\\ )+)")
# The characters a path read past its budget may end before, each where a token may end.
MARKUP_CHARACTERS = frozenset("*_[]()<>!`\\")
# How many of those an unsure import is cut before, its first ones, besides the whole path: a path the file's author
# fills with markup would otherwise give a candidate per character, each as long as the path, so the reading and the
# INFO naming them would grow with the square of the path.
UNSURE_CUTS = 8
# A line that is a list marker alone, after the blockquote and list item markers that hold it: markdown_sections'
# walk opens no item at it, where CommonMark and Claude Code's lexer open an empty one (`_unsure_code`).
BARE_LIST_MARKER = re.compile(rf"{CONTAINER_MARKERS}{LIST_MARKER}[ \t]*")
# A line that is a list item marker and a space or tab alone, after any blockquote markers: an empty list item, never a
# setext heading's underline (`_heading_lines`).
LIST_ITEM_LINE = re.compile(rf"[\s>]*{LIST_MARKER}[ \t]+")
# What opens a line before its first list item marker: spaces, tabs, and blockquote markers (`_starts_paragraph`).
QUOTE_MARKERS = re.compile(r"[\s>]*")
# A list item marker and the space after it that, first on a line after QUOTE_MARKERS, may start a paragraph anew.
SPACED_LIST_MARKER = re.compile(rf"{LIST_MARKER} ")
# A list item marker a space or tab follows (`_last_list_marker`).
LIST_MARKER_BEFORE_SPACE = re.compile(rf"{LIST_MARKER}(?=[ \t])")


# The inline lexer below follows marked v15.0.0 (https://github.com/markedjs/marked), the lexer Claude Code's own
# Markdown lexer derives from, as far as it decides where a text token starts and ends, with GitHub's extensions off.
# marked's copyright and permission notice, from its LICENSE.md at v15.0.0, follows as it is written there.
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
# JavaScript's `.` stops at these line terminators, and its `\s` is JS_SPACE.
JS_DOT = r"[^\n\r\u2028\u2029]"
INLINE_ESCAPE = re.compile(r"""\\[!"#$%&'()*+,\-./:;<=>?@\[\]\\^_`{|}~]""")
INLINE_BREAK = re.compile(rf"(?: {{2,}}|\\)\n(?![{JS_SPACE}]*\Z)")
TAG_CLOSING = re.compile(rf"</[a-zA-Z][\w:-]*[{JS_SPACE}]*>", re.ASCII)
TAG_OPEN = re.compile(
    rf"<[a-zA-Z][\w-]*(?:[{JS_SPACE}]+[a-zA-Z:_][\w.:-]*(?:[{JS_SPACE}]*=[{JS_SPACE}]*"
    rf"""(?:"[^"]*"|'[^']*'|[^{JS_SPACE}"'=<>`]+))?)*?[{JS_SPACE}]*/?>""",
    re.ASCII,
)
TAG_DECLARATION = re.compile(rf"<![a-zA-Z]+[{JS_SPACE}]")
AUTOLINK = re.compile(
    rf"<(?:[a-zA-Z][a-zA-Z0-9+.-]{{1,31}}:[^{JS_SPACE}\x00-\x1f<>]*"
    r"|[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+(?![-_]))>"
)
INLINE_LABEL = rf"(?:\[(?:\\{JS_DOT}|[^\[\]\\])*\]|\\{JS_DOT}|`[^`]*`|[^\[\]\\`])*?"
# An inline link, read in parts so that finding where its destination ends takes no backtracking over it.
LINK_HEAD = re.compile(rf"!?\[({INLINE_LABEL})\]\([{JS_SPACE}]*")
LINK_ANGLE = re.compile(rf"<(?:\\{JS_DOT}|[^\n<>\\])+>")
HREF_STOP = re.compile(rf"[{JS_SPACE}\x00-\x1f]")
LINK_TAIL = re.compile(
    rf"(?:[{JS_SPACE}]+"
    r"""("(?:\\"?|[^"\\])*"|'(?:\\'?|[^'\\])*'|\((?:\\\)?|[^)\\])*\)))?"""
    rf"[{JS_SPACE}]*\)"
)
BLOCK_LABEL = rf"(?![{JS_SPACE}]*\])(?:\\{JS_DOT}|[^\[\]\\])+"
REFERENCE_LINK = re.compile(rf"!?\[({INLINE_LABEL})\]\[({BLOCK_LABEL})\]")
SHORT_LINK = re.compile(rf"!?\[({BLOCK_LABEL})\](?:\[\])?")
REFERENCE_SEARCH = re.compile(rf"{REFERENCE_LINK.pattern}|{SHORT_LINK.pattern}(?!\()")
# A reference link definition's label at a line's start, after the blockquote and list item markers that hold it.
DEFINITION_LABEL = re.compile(rf"[ ]{{0,3}}\[({BLOCK_LABEL})\]:")
JS_SPACE_RUN = re.compile(rf"[{JS_SPACE}]+")
JS_SPACE_END = re.compile(rf"[{JS_SPACE}]+\Z")
JS_SPACE_START = re.compile(rf"\A[{JS_SPACE}]+")
BLOCK_SKIP = re.compile(rf"\[[^\[\]]*?\]\((?:\\{JS_DOT}|[^\\()]|\((?:\\{JS_DOT}|[^\\()])*\))*\)|`[^`]*?`|<[^<>]*?>")
ORPHAN_STAR = re.compile(r"[^_*]*?__[^_*]*?\*[^_*]*?(?=__)")
ORPHAN_UNDERSCORE = re.compile(r"[^_*]*?\*\*[^_*]*?_[^_*]*?(?=\*\*)")
# Where a text token stops: before a character another token may start at, or after the last character before the
# spaces of a hard line break, each run of spaces tried once, at its first space.
TEXT_STOP = re.compile(r"[\\<!\[`*_]|(?<! ) {2,}\n")
SPACES_BEFORE_BREAK = re.compile(r" {2,}\n")
ASTRAL_ESCAPE = re.compile(r"\\([\U00010000-\U0010ffff])")
# A single JavaScript string unit stands for a character past U+FFFF where marked reads one unit alone.
LONE_SURROGATE = "\udc00"
SPACE_CLASS, PUNCTUATION_CLASS, OTHER_CLASS = 0, 1, 2
LEFT_RUN, RIGHT_RUN, BOTH_RUN = 1, 2, 3
WORK_PER_CHARACTER = 128
WORK_ALLOWANCE = 4096

# Claude Code's block lexer derives from marked as well. Where it decides which later lines a list item keeps and what
# text a setext underline makes a heading, this reader follows marked v15.0.0's list and lheading rules (the notice
# above), as far as Claude Code's own lexer agrees with them, and Claude Code's lexer where it does not, as read from
# its behavior: it starts no list at a marker with one space or tab after it and nothing more (CLAUDE_NO_LIST), opens
# an empty item where a paragraph is open (CLAUDE_EMPTY_ITEM), counts a blockquote marker only up to three spaces in
# (MARKED_QUOTE), and trims only JavaScript's whitespace, and it reads a list item inside a blockquote its own way
# (`_list_lines`). A list item's marker as marked reads one, up to three spaces in; a tab as marked expands it in a
# later line it keeps by its indentation, to four spaces wherever it stands, where a lazy line keeps its tabs as
# written; and what starts a block no lazy line continues a paragraph past, at
# most one column short of the item's text and three columns in: an ATX heading's #, whatever follows it, a fence's
# run, whatever follows it, and a thematic break. An item ends at such a line, or at a comment, a tag opening with a
# letter, or a list item marker, which opens the list's next item.
MARKED_LIST_MARKER = re.compile(r"[ ]{0,3}(?:[-+*]|\d{1,9}[.)])")
MARKED_TAB = "    "
MARKED_BREAK = r"(?:- *- *-[- ]*|_ *_ *_[_ ]*|[*] *[*] *[*][* ]*)$"
MARKED_BLOCK_START = re.compile(rf"#|```|~~~|{MARKED_BREAK}")
MARKED_ITEM_END = re.compile(
    rf"{MARKED_BLOCK_START.pattern}|<!--|<[A-Z].*>|(?P<marker>(?:\d{{1,9}}[).]|[-+*])(?![^\t ]))", re.IGNORECASE
)
# A line marked reads as indented code, which no lazy line continues.
MARKED_INDENTED_CODE = re.compile(r"(?: {0,3}\t| {4})[\t ]*[^\t ]")
# A list item's marker as marked opens a nested item on a line of another item's text.
MARKED_ITEM_START = re.compile(r"[ ]{0,3}(?:[-+*]|\d{1,9}[.)])(?:[ \t]|$)")
# What ends a blockquote at a line without its marker, where a lazy line would otherwise continue its paragraph, but
# for an ATX heading and a backtick fence, which `_ends_quote` reads through markdown_sections. `_ends_quote` reads the
# line after its blockquote markers, so marked's `>` is left out, and so are the block names HTML_BLOCK_STARTS reads,
# since the HTML block they start holds each line up to the blank one that ends the reading as before too; `meta`,
# which marked names and CommonMark does not, starts none there.
MARKED_QUOTE_END = re.compile(
    rf"(?: {{0,3}}(?:[-+*] |1[).] |~~~|{MARKED_BREAK})| *$|<(?:!--|{HTML_RAW_NAMES}|/?meta(?:[ >]|/>|$)))"
)
# A line marked's lheading lets no setext heading's text hold: a tag alone, three columns in at most.
MARKED_LONE_TAG = re.compile(r"<[^\n>]+>")
# A blockquote marker as Claude Code's lexer reads one, up to three spaces in, and what it takes off with it.
MARKED_QUOTE = re.compile(r"[ ]{0,3}>[ \t]?")
# A setext underline a lazy line of a list item can be, after its blockquote markers: up to three spaces, the run, and
# spaces, never a tab, since a lazy line keeps its tabs as written.
MARKED_UNDERLINE = re.compile(r"[ ]{0,3}(?:=+|-+)[ ]*")
# A list item marker on a line of its own with one space or tab after it, where Claude Code's lexer starts no list,
# unlike marked, and reads the line as a paragraph's; within a list it still opens the list's next item.
CLAUDE_NO_LIST = re.compile(r"[ ]{0,3}(?:[-+*]|\d{1,9}[.)])[ \t]")
# An empty list item Claude Code's lexer opens where a paragraph is open, unlike CommonMark: a marker that may interrupt
# one, a bullet other than - or the number 1, and two or more spaces or tabs after it. A - there underlines the
# paragraph.
CLAUDE_EMPTY_ITEM = re.compile(r"[ ]{0,3}(?:[+*]|1[.)])[ \t]{2,}")
# How Claude Code's lexer reads a line after the lines of a list item it has kept (`_marked_verdict`).
IN_ITEM, LAZY_LINE, NEXT_ITEM, ITEM_ENDED, READ_AS_BEFORE = "in", "lazy", "next item", "ended", "as before"


class _OverBudget(Exception):
    """A unit's reading did more work than its budget allows."""


def _class_of(character: str) -> int:
    """Whether a character is JavaScript whitespace, Unicode punctuation or a symbol, or neither; none, past an end, is
    whitespace."""
    if not character or character in JS_SPACE_SET:
        return SPACE_CLASS
    return PUNCTUATION_CLASS if unicodedata.category(character)[0] in "PS" else OTHER_CLASS


# The characters JS_SPACE spells, one by one.
JS_SPACE_SET = frozenset("\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff") | {
    chr(code) for code in range(0x2000, 0x200B)
}


@dataclass
class _Budget:
    left: int

    def spend(self, work: int) -> None:
        self.left -= work
        if self.left < 0:
            raise _OverBudget


@dataclass
class _Piece:
    """A string the lexer reads as one call reads its source: the text, each character's column in the unit, and the
    unit's spans read as an HTML token, by where they start."""

    text: str
    columns: list[int]
    opaque: dict[int, int] = field(default_factory=dict)


@dataclass
class _DelimiterRuns:
    """The runs of one delimiter character in a piece's mask that close or open emphasis, in order: where each starts,
    its length, and its kind; and, from each, how much the runs from it on can close."""

    starts: list[int]
    lengths: list[int]
    kinds: list[int]
    closable: list[int]


class _InlineLexer:
    """One piece's lexing: its text tokens, merged, and the pieces it holds that are lexed as their own calls."""

    def __init__(self, piece: _Piece, links: frozenset[str], budget: _Budget) -> None:
        self.piece = piece
        self.text = piece.text
        self.links = links
        self.budget = budget
        budget.spend(len(self.text) + 1)
        partial = [
            (begin, end)
            for begin, end in sorted(piece.opaque.items())
            if not (self.text.startswith("<!--", begin) and self.text.endswith("-->", 0, end))
        ]
        self.mask = _covered(_mask(self.text, links), partial)
        self.opaque_starts = sorted(piece.opaque)
        self.run = (0, 0)
        self.runs = {character: _delimiter_runs(self.mask, character) for character in "*_"}
        self.backticks: dict[int, list[int]] = {}
        for run in BACKTICK_RUN.finditer(self.text):
            self.backticks.setdefault(run.end() - run.start(), []).append(run.start())
        self.found: dict[str, tuple[int, int]] = {}
        self.parentheses: dict[int, tuple[int, int]] = {}
        self.texts: list[tuple[int, int]] = []
        self.in_text = False
        self.inner: list[_Piece] = []

    def lex(self) -> None:
        text = self.text
        position, previous, keep = 0, "", False
        while position < len(text):
            self.budget.spend(1)
            if not keep:
                previous = ""
            keep = False
            end = self._token(position, previous)
            if end is not None:
                position = end
                continue
            end = self._reference_text(position)
            if end is not None:
                self._add_text(position, end)
                position = end
                continue
            end = self._text_end(position)
            self._add_text(position, end)
            if text[end - 1] != "_":
                previous = text[end - 1] if ord(text[end - 1]) <= 0xFFFF else LONE_SURROGATE
            keep = True
            position = end

    def _add_text(self, start: int, end: int) -> None:
        """A text token, merged into the one before it when that is text too, as marked merges them."""
        if self.in_text:
            self.texts[-1] = (self.texts[-1][0], end)
        else:
            self.texts.append((start, end))
        self.in_text = True

    def _token(self, position: int, previous: str) -> int | None:
        """The end of the token other than text that starts at `position`, as marked tries each in its order."""
        text = self.text
        character = text[position]
        end = self.piece.opaque.get(position)
        if end is None and character == "\\":
            escape = INLINE_ESCAPE.match(text, position)
            end = escape.end() if escape else None
        if end is None and character == "<":
            end = self._tag(position)
        if end is None and character in "![":
            end = self._link(position)
        if end is None and character in "*_":
            end = self._emphasis(position, previous)
        if end is None and character == "`":
            end = self._code_span(position)
        if end is None and character in " \\":
            hard = INLINE_BREAK.match(text, position)
            end = hard.end() if hard else None
        if end is None and character == "<":
            autolink = AUTOLINK.match(text, position)
            end = autolink.end() if autolink else None
        if end is not None:
            self.in_text = False
        return end

    def _find(self, needle: str, start: int) -> int:
        """Where `needle` first occurs at or after `start`, or -1, each search reused while later starts reach it."""
        known = self.found.get(needle)
        if known is not None and known[0] <= start and (known[1] == -1 or start <= known[1]):
            return known[1]
        if needle == "href stop":
            stop = HREF_STOP.search(self.text, start)
            at = stop.start() if stop else len(self.text)
        else:
            at = self.text.find(needle, start)
        self.budget.spend((at if at != -1 else len(self.text)) - start + 1)
        self.found[needle] = (start, at)
        return at

    def _last_parenthesis(self, start: int, stop: int) -> int:
        """The last ) at or after `start` and before `stop`, or -1, each search reused for later starts."""
        known = self.parentheses.get(stop)
        if known is None or known[0] > start:
            known = (start, self.text.rfind(")", start, stop))
            self.budget.spend(stop - start + 1)
            self.parentheses[stop] = known
        return known[1] if known[1] >= start else -1

    def _tag(self, position: int) -> int | None:
        text = self.text
        if text.startswith("<!--", position):
            if text.startswith("->", position + 4):
                return position + 6
            if text.startswith(">", position + 4):
                return position + 5
            close = self._find("-->", position + 4)
            return close + 3 if close != -1 else None
        if text.startswith("<?", position):
            close = self._find("?>", position + 2)
            return close + 2 if close != -1 else None
        if text.startswith("<![CDATA[", position):
            close = self._find("]]>", position + 9)
            return close + 3 if close != -1 else None
        declaration = TAG_DECLARATION.match(text, position)
        if declaration:
            close = self._find(">", declaration.end())
            return close + 1 if close != -1 else None
        tag = TAG_CLOSING.match(text, position) or TAG_OPEN.match(text, position)
        return tag.end() if tag else None

    def _link_end(self, head: re.Match[str]) -> tuple[int, str] | None:
        """Where the inline link `head` starts ends, and its destination, trying each place its destination may end in
        the order marked's expression backtracks through them: an angle-bracketed one, the run up to whitespace or a
        control character, the last ) in that run, and, after whitespace, an empty one."""
        text = self.text
        start = head.end()
        candidates: list[tuple[int, int]] = []
        angle = LINK_ANGLE.match(text, start)
        if angle:
            candidates.append((start, angle.end()))
        stop = self._find("href stop", start)
        candidates.append((start, stop))
        parenthesis = self._last_parenthesis(start, stop)
        if parenthesis != -1:
            candidates.append((start, parenthesis))
        if start > head.start(1) + len(head.group(1)) + 2:
            candidates.append((start - 1, start - 1))
        for href_start, href_end in candidates:
            tail = LINK_TAIL.match(text, href_end)
            if tail:
                self.budget.spend(tail.end() - href_end + 1)
                return tail.end(), text[href_start:href_end]
        return None

    def _link(self, position: int) -> int | None:
        head = LINK_HEAD.match(self.text, position)
        found = self._link_end(head) if head else None
        if head is None or found is None:
            return self._reference(position)
        end, href = found
        self.budget.spend(end - position)
        raw, label = self.text[position:end], head.group(1)
        trimmed = JS_SPACE_END.sub("", JS_SPACE_START.sub("", href))
        if trimmed.startswith("<"):
            if not trimmed.endswith(">") or (len(trimmed) - len(trimmed[:-1].rstrip("\\"))) % 2 == 0:
                return self._reference(position)
        else:
            closing = _closing_parenthesis(href)
            if closing > -1:
                start = 5 if raw.startswith("!") else 4
                raw = JS_SPACE_END.sub("", raw[: start + len(label) + closing])
        self.inner.append(self._label_piece(head.start(1), label))
        return position + len(raw)

    def _reference(self, position: int) -> int | None:
        """The end of a reference link to a defined label at `position`; a reference to an undefined one is text."""
        if not self.links:
            return None
        reference = REFERENCE_LINK.match(self.text, position) or SHORT_LINK.match(self.text, position)
        if reference is None:
            return None
        names = reference.groups()
        name = names[1] if len(names) > 1 and names[1] else names[0]
        if JS_SPACE_RUN.sub(" ", name).lower() not in self.links:
            return None
        self.inner.append(self._label_piece(reference.start(1), reference.group(1)))
        return reference.end()

    def _reference_text(self, position: int) -> int | None:
        """The end of the one character a reference to an undefined label leaves as text, or None."""
        if self.text[position] not in "![":
            return None
        if REFERENCE_LINK.match(self.text, position) or SHORT_LINK.match(self.text, position):
            return position + 1
        return None

    def _label_piece(self, start: int, label: str) -> _Piece:
        """A link's text as marked lexes it, each escaped bracket read unescaped, its columns kept."""
        columns = self.piece.columns
        kept: list[int] = []
        index = 0
        while index < len(label):
            if label[index] == "\\" and label[index + 1 : index + 2] in ("[", "]"):
                index += 1
            kept.append(index)
            index += 1
        text = "".join(label[at] for at in kept)
        where = {start + at: new for new, at in enumerate(kept)}
        opaque = {
            where[begin]: where.get(end, len(text))
            for begin, end in self.piece.opaque.items()
            if begin in where and end <= start + len(label)
        }
        return _Piece(text, [columns[start + at] for at in kept], opaque)

    def _emphasis(self, position: int, previous: str) -> int | None:
        text = self.text
        character = text[position]
        if self.run[0] <= position < self.run[1]:
            run_end = self.run[1]
        else:
            run_end = position
            while run_end < len(text) and text[run_end] == character:
                run_end += 1
            self.budget.spend(run_end - position)
            self.run = (position, run_end)
        if run_end == len(text) or _class_of(text[run_end]) == SPACE_CLASS:
            return None
        after = _class_of(text[run_end])
        if character == "_" and after == OTHER_CLASS and previous and unicodedata.category(previous)[0] in "LN":
            return None
        if after == PUNCTUATION_CLASS and previous and (previous in "*_" or _class_of(previous) == OTHER_CLASS):
            return None
        closer = self._closer(character, run_end, run_end - position)
        if closer is None:
            return None
        end, size = closer
        self.inner.append(self._slice(position + size, end - size))
        return end

    def _closer(self, character: str, start: int, opening: int) -> tuple[int, int] | None:
        """Where the emphasis a run of `opening` delimiters ending at `start` opens ends, and how many delimiters wrap
        its text on each side, by marked's search for a closing run in the mask."""
        runs = self.runs[character]
        skip = (ORPHAN_STAR if character == "*" else ORPHAN_UNDERSCORE).match(self.mask, start)
        first = max(start, skip.end()) if skip else start
        index = bisect_right(runs.starts, first)
        total, middle = opening, 0
        while index < len(runs.starts):
            self.budget.spend(1)
            if total > runs.closable[index]:
                return None
            length, kind = runs.lengths[index], runs.kinds[index]
            index += 1
            if kind == LEFT_RUN:
                total += length
                continue
            if kind == BOTH_RUN and opening % 3 and not (opening + length) % 3:
                middle += length
                continue
            total -= length
            if total > 0:
                continue
            closing = min(length, length + total + middle)
            end = runs.starts[index - 1] + closing
            return end, 1 if min(opening, closing) % 2 else 2
        return None

    def _slice(self, start: int, end: int) -> _Piece:
        opaque = {begin - start: stop - start for begin, stop in self.piece.opaque.items() if start <= begin < end}
        return _Piece(self.text[start:end], self.piece.columns[start:end], opaque)

    def _code_span(self, position: int) -> int | None:
        run = BACKTICK_RUN.match(self.text, position)
        if run is None:
            return None
        length = run.end() - position
        starts = self.backticks.get(length, [])
        index = bisect_right(starts, position + length)
        self.budget.spend(1)
        return starts[index] + length if index < len(starts) else None

    def _text_end(self, position: int) -> int:
        text = self.text
        first = BACKTICK_RUN.match(text, position)
        after = first.end() if first else position + 1
        if SPACES_BEFORE_BREAK.match(text, after):
            return after
        stop = TEXT_STOP.search(text, after)
        end = stop.start() if stop else len(text)
        index = bisect_right(self.opaque_starts, position)
        if index < len(self.opaque_starts):
            end = min(end, max(after, self.opaque_starts[index]))
        self.budget.spend(end - position)
        return end


def _closing_parenthesis(href: str) -> int:
    """marked's findClosingBracket for parentheses: the index of the first unbalanced ), or -1."""
    if ")" not in href:
        return -1
    level = 0
    index = 0
    while index < len(href):
        if href[index] == "\\":
            index += 1
        elif href[index] == "(":
            level += 1
        elif href[index] == ")":
            level -= 1
            if level < 0:
                return index
        index += 1
    return -1


def _mask(text: str, links: frozenset[str]) -> str:
    """marked's mask of a call's source: defined reference links, then inline links, code between single backticks,
    and anything between < and >, each as [aa…], then escaped punctuation as ++."""
    masked = text
    if links:
        references = [
            reference.span()
            for reference in REFERENCE_SEARCH.finditer(masked)
            if reference.group()[reference.group().rfind("[") + 1 : -1] in links
        ]
        masked = _covered(masked, references)
    masked = _covered(masked, [skipped.span() for skipped in BLOCK_SKIP.finditer(masked)])
    pieces: list[str] = []
    index = 0
    while (at := masked.find("\\", index)) != -1:
        if at + 1 < len(masked) and _class_of(masked[at + 1]) == PUNCTUATION_CLASS:
            pieces.append(masked[index:at] + "++")
            index = at + 2
        else:
            pieces.append(masked[index : at + 1])
            index = at + 1
    return "".join(pieces) + masked[index:]


def _covered(text: str, spans: list[tuple[int, int]]) -> str:
    """`text` with each span, the spans in order and apart, written as [aa…], keeping its length."""
    pieces: list[str] = []
    index = 0
    for start, end in spans:
        pieces.append(text[index:start])
        pieces.append("[" + "a" * (end - start - 2) + "]" if end - start > 1 else "a")
        index = end
    pieces.append(text[index:])
    return "".join(pieces)


def _delimiter_runs(mask: str, character: str) -> _DelimiterRuns:
    """Each run of `character` in the mask that closes, opens, or may do either, as marked's closing search reads it by
    the characters on either side: a run after whitespace or before whitespace or the end, but not both, or between
    punctuation, or, for *, between other characters."""
    starts: list[int] = []
    lengths: list[int] = []
    kinds: list[int] = []
    for run in re.finditer(re.escape(character) + "+", mask):
        if run.start() == 0:
            continue
        before = _class_of(mask[run.start() - 1])
        after = _class_of(mask[run.end()] if run.end() < len(mask) else "")
        kind = _run_kind(before, after, character)
        if kind:
            starts.append(run.start())
            lengths.append(run.end() - run.start())
            kinds.append(kind)
    closable = [0] * (len(starts) + 1)
    for index in range(len(starts) - 1, -1, -1):
        closable[index] = closable[index + 1] + (lengths[index] if kinds[index] != LEFT_RUN else 0)
    return _DelimiterRuns(starts, lengths, kinds, closable)


def _run_kind(before: int, after: int, character: str) -> int:
    if before == PUNCTUATION_CLASS and after == SPACE_CLASS:
        return RIGHT_RUN
    if before == OTHER_CLASS and after != OTHER_CLASS:
        return RIGHT_RUN
    if before != OTHER_CLASS and after == OTHER_CLASS:
        return LEFT_RUN
    if before == SPACE_CLASS and after == PUNCTUATION_CLASS:
        return LEFT_RUN
    if before == PUNCTUATION_CLASS and after == PUNCTUATION_CLASS:
        return BOTH_RUN
    if before == OTHER_CLASS and after == OTHER_CLASS and character == "*":
        return BOTH_RUN
    return 0


@dataclass(frozen=True)
class ClaudeImports:
    """The @path imports a CLAUDE.md file holds, in order: those that load; those inside HTML the memory page does not
    say Claude Code reads an import from, an HTML block other than a comment's or a comment within a line; those
    on a line read as code where Claude Code's lexer may read text (`_unsure_code`); and each path an import may load
    as where the readings of the Markdown around it disagree (`_merged_imports`)."""

    loaded: list[str]
    in_html: list[str]
    in_unsure_code: list[str] = field(default_factory=list)
    in_unsure_markup: list[str] = field(default_factory=list)


def claude_imports(text: str) -> list[str]:
    """The @path imports in a CLAUDE.md file that load, in order (`read_claude_imports`)."""
    return read_claude_imports(text).loaded


def read_claude_imports(text: str) -> ClaudeImports:
    """The @path imports in a CLAUDE.md file, in order, skipping code blocks, code spans, and block-level HTML comments
    as Claude Code does, and setting apart those inside other HTML, those on code lines Claude Code's lexer may read
    as text (`_unsure_code`), and those whose readings disagree. markdown_sections reads the code blocks, fenced or
    indented, those a blockquote or list item holds included, as CommonMark reads them; hidden_comments reads the
    comments, which `_html_comments` sorts into block-level and inline ones; and `_html_block_lines` reads the other
    HTML blocks, each read before the code blocks (`_html_and_code`). The inline lexer reads each line on its own and,
    since emphasis and a code span may cross a line break inside a paragraph, each run of lines `_paragraphs` gives,
    with the blockquote and list item markers that hold a line blanked, and again with the file's reference link
    labels defined when it holds any (`_readings`). A line a comment ends on is also read raw, as Claude Code reads
    the rest of a block-level comment's line. An import is placed where every reading that finds it gives the same
    path, and named as unknown otherwise (`_merged_imports`). A line a list item holds is also read raw, as Claude
    Code reads a list item's text token, its code spans and markup included (`_raw_lines`), and so is one Claude
    Code's lexer keeps in an item by marked's list rule (`_list_lines`), whose setext underlines `_heading_lines`
    reads."""
    lines = text_lines(text)
    joined = "\n".join(lines)
    comments = hidden_spans(joined)
    lists = _list_lines(lines)
    headings, underlines = _heading_lines(lines, lists)
    code, html, block_comments, inline_comments = _html_and_code(lines, comments, lists, underlines)
    delimiters, insides = _comment_parts(joined, inline_comments)
    uncommented = _blanked(joined, comments).split("\n")
    in_html_text = _blanked(joined, block_comments + delimiters).split("\n")
    comment_text = _blanked(joined, _between(insides, len(joined))).split("\n")
    unsure = _unsure_code(lines, code, ends_open=text[-1:] not in ("\n", "\r"))
    starts = line_starts(joined)
    html_ends = {index for index in html if index + 1 not in html}
    html_ends |= {line_index(starts, end - 1) for _, end in block_comments}
    unread = headings - _followed_headings(lists, underlines)
    raw = _raw_lines(lines, code | html | unread, html | unread, html_ends, lists)
    readings = _readings(
        lines, _blanked(joined, block_comments), inline_comments, _paragraphs(lines, code | html, headings, unsure)
    )
    # Claude Code reads the rest of a block-level comment's last line raw, as the HTML token's, and the audit may read
    # a comment as within a line that it reads as block-level, so on the line any comment ends on that raw reading is
    # complete: where it finds no import, one another reading places there is named as unknown.
    for _, end in comments:
        index = line_index(starts, end - 1)
        readings[index].append(replace(_raw_reading(uncommented[index]), complete=True))
    loaded: list[str] = []
    in_html: list[str] = []
    in_unsure_code: list[str] = []
    in_unsure_markup: list[str] = []
    for index, line in enumerate(uncommented):
        # An HTML block's lines are its own, so a fence-like line it holds is no fence.
        if index in html:
            in_html.extend(_all_imports(in_html_text[index]))
            continue
        placed, unsettled = _merged_imports(readings[index])
        if index in raw or index in unsure:
            placed += _added(placed + unsettled, _raw_imports(line))
        if index in code:
            if index in unsure:
                in_unsure_code.extend(placed + unsettled)
            continue
        loaded.extend(placed)
        in_unsure_markup.extend(unsettled)
        in_html.extend(_all_imports(comment_text[index]))
    return ClaudeImports(loaded, in_html, in_unsure_code, in_unsure_markup)


@dataclass
class _Reading:
    """The imports one reading of a line finds, by the column of each @: each path it places, and the paths it may load
    as where the reading cannot settle it. A complete reading's finding no import at a column disagrees with a
    reading that finds one there; another reading's only leaves it to the readings that do."""

    placed: dict[int, str] = field(default_factory=dict)
    unsure: dict[int, list[str]] = field(default_factory=dict)
    complete: bool = False


def _readings(
    lines: list[str], prose: str, inline_comments: list[tuple[int, int]], paragraphs: list[list[tuple[int, int]]]
) -> list[list[_Reading]]:
    """Each line's readings by the inline lexer: the line alone, and each run of lines holding it that `paragraphs`
    gives, each read with no reference link label defined and, when the file defines any, with its labels defined.
    `prose` is the file's text, its lines joined, with its block-level comments blanked; a comment within a line is
    read as one HTML token, cut at the unit's ends."""
    starts = line_starts(prose)
    labels = _defined_labels(lines)
    label_sets: list[frozenset[str]] = [frozenset(), labels] if labels else [frozenset()]
    runs = {(index, index) for index in range(len(lines))}
    runs |= {run for reading in paragraphs for run in reading}
    found: list[list[_Reading]] = [[] for _ in lines]
    for first, last in sorted(runs):
        begin, end = starts[first], starts[last] + len(lines[last])
        unit = "\n".join(
            " " * len(_container_prefix(lines[index]))
            + prose[starts[index] + len(_container_prefix(lines[index])) : starts[index] + len(lines[index])]
            for index in range(first, last + 1)
        )
        opaque = {
            max(start, begin) - begin: min(stop, end) - begin
            for start, stop in inline_comments
            if start < end and stop > begin
        }
        for labels_defined in label_sets:
            reading = _inline_imports(unit, opaque, labels_defined)
            by_line = [_Reading() for _ in range(first, last + 1)]
            for column, path in reading.placed.items():
                index = line_index(starts, begin + column)
                by_line[index - first].placed[begin + column - starts[index]] = path
            for column, paths in reading.unsure.items():
                index = line_index(starts, begin + column)
                by_line[index - first].unsure[begin + column - starts[index]] = paths
            for index, line_reading in enumerate(by_line, start=first):
                found[index].append(line_reading)
    return found


def _defined_labels(lines: list[str]) -> frozenset[str]:
    """The reference link labels the lines define, as marked keys them: whitespace runs as one space, lowercased. A
    line read as a definition that is none, as in a code block, only adds a reading."""
    labels = set()
    for line in lines:
        label = DEFINITION_LABEL.match(line, len(_container_prefix(line)))
        if label:
            labels.add(JS_SPACE_RUN.sub(" ", label.group(1)).lower())
    return frozenset(labels)


def _inline_imports(text: str, opaque: dict[int, int], labels: frozenset[str]) -> _Reading:
    """The imports Claude Code's lexer finds in a unit's inline text, by the column of each @, `opaque` holding the
    spans read as an HTML token by where each starts. Past its budget of work, or where a backslash stands before
    punctuation beyond U+FFFF, which JavaScript's mask shortens, every @ is unsure (`_unsure_reading`)."""
    if "@" not in text:
        return _Reading()
    if any(_class_of(escaped) == PUNCTUATION_CLASS for escaped in ASTRAL_ESCAPE.findall(text)):
        return _unsure_reading(text)
    budget = _Budget(WORK_PER_CHARACTER * len(text) + WORK_ALLOWANCE)
    queue = [_Piece(text, list(range(len(text))), dict(opaque))]
    reading = _Reading()
    try:
        while queue:
            lexer = _InlineLexer(queue.pop(), labels, budget)
            lexer.lex()
            queue.extend(lexer.inner)
            for start, end in lexer.texts:
                for match in RAW_IMPORT.finditer(lexer.text[start:end]):
                    if path := _import_path(match.group(1)):
                        reading.placed[lexer.piece.columns[start + match.start()]] = path
    except _OverBudget:
        return _unsure_reading(text)
    return reading


def _unsure_reading(text: str) -> _Reading:
    """Every @ after no letter or digit, each with the paths it may load as: cut before each of the first UNSURE_CUTS
    characters that may end its token, and not cut."""
    reading = _Reading()
    for match in ANY_IMPORT.finditer(text):
        written = match.group(1)
        markup = (index for index, character in enumerate(written) if character in MARKUP_CHARACTERS)
        cuts = list(islice(markup, UNSURE_CUTS))
        paths = [path for cut in (*cuts, len(written)) if (path := _import_path(written[:cut]))]
        if paths:
            reading.unsure[match.start()] = list(dict.fromkeys(paths))
    return reading


def _raw_reading(line: str) -> _Reading:
    """A line's imports read raw, as one text token."""
    return _Reading(
        {match.start(): path for match in RAW_IMPORT.finditer(line) if (path := _import_path(match.group(1)))}
    )


def _added(found: list[str], more: list[str]) -> list[str]:
    """The paths of `more` beyond those `found` holds, each counted as often as it is written."""
    return list((Counter(more) - Counter(found)).elements())


def _raw_imports(line: str) -> list[str]:
    """The paths Claude Code loads for the imports of a line it reads raw, as a list item's text token, after the
    blockquote and list item markers that hold the line: its code spans and markup included, so the backtick closing a
    span, or the * closing emphasis, is part of a path it ends."""
    markers = re.match(CONTAINER_MARKERS, line)
    content = line[markers.end() :] if markers else line
    return [path for match in RAW_IMPORT.finditer(content) if (path := _import_path(match.group(1)))]


@dataclass
class _MarkedItem:
    """A list item as Claude Code's lexer reads the lines after its first, following marked's list rule: the line it
    opens on; the list item, if any, whose blockquotes it is read in (`unquoted`); how many blockquotes hold it; the
    column its text starts at, marked's `indent`; whether a blank line, or an empty first line, has been seen in it;
    the line before, as marked slices it at that column; and its marker's kind, its bullet or its number's delimiter,
    which a later item of its list shares."""

    start: int
    holder: ListItem | None
    quotes: int
    column: int
    saw_blank: bool
    previous: str
    kind: str

    def unquoted(self, line: str) -> str:
        """A line without the blockquote markers that hold the item."""
        return self.holder.unquoted(line) if self.holder is not None else line


def _marked_item(start: int, holder: ListItem | None, quotes: int, line: str) -> _MarkedItem:
    """The item that opens on `line`, its blockquote markers taken off, as marked opens one: its text is what follows
    the marker, each tab it opens with read as three spaces, and its column is the marker's width and the spaces after
    it, or one past the marker when its text is empty or more than four spaces follow; an empty text is a blank line
    seen."""
    marker = MARKED_LIST_MARKER.match(line)
    width = marker.end() if marker else 0
    rest = line[width:]
    tabs = len(rest) - len(rest.lstrip("\t"))
    text = "   " * tabs + rest[tabs:]
    spaces = len(rest) - len(rest.lstrip(" "))
    empty = _js_blank(text)
    kind = line[width - 1] if width else ""
    return _MarkedItem(start, holder, quotes, width + (1 if empty or spaces > 4 else spaces), empty, text, kind)


def _js_blank(text: str) -> bool:
    """Whether a text is empty once JavaScript trims it, which takes off JS_SPACE but not U+001C to U+001F or U+0085,
    as Python's strip does."""
    return all(character in JS_SPACE_SET for character in text)


def _marked_verdict(item: _MarkedItem, line: str) -> str:
    """How Claude Code's lexer reads `line` after the lines of `item` it has kept, following marked's list rule, the
    item's state updated: NEXT_ITEM at a list item marker MARKED_ITEM_END reads; ITEM_ENDED at a heading or a tag it
    reads; READ_AS_BEFORE at a fence, a thematic break, or a comment it reads, where this reader's model of what
    follows is not exact (`_list_lines`); IN_ITEM for a blank line or one indented to the item's text, tabs as four
    spaces; and otherwise LAZY_LINE, a lazy line the item keeps, unless a blank line has been seen in the item or the
    line before is one no lazy line continues (`_continues`), where the item has ended."""
    raw = item.unquoted(line)
    expanded = raw.replace("\t", MARKED_TAB)
    most = min(3, item.column - 1)
    first = _first_non_space(raw)
    ends = MARKED_ITEM_END.match(raw, first) if first <= most else None
    if ends:
        if ends.group("marker"):
            return NEXT_ITEM
        return ITEM_ENDED if raw[first] in "#<" and not raw.startswith(COMMENT_OPENER, first) else READ_AS_BEFORE
    blank = _js_blank(raw)
    if blank or _first_non_space(expanded) >= item.column:
        item.saw_blank = item.saw_blank or blank
        item.previous = expanded[item.column :]
        return IN_ITEM
    if item.saw_blank or not _continues(item.previous, most):
        return ITEM_ENDED
    item.previous = expanded[item.column :]
    return LAZY_LINE


def _continues(previous: str, most: int) -> bool:
    """Whether marked lets a lazy line continue the paragraph `previous`, the line before as it slices it, is a line
    of: one that is no indented code, and opens no heading, fence, or thematic break at most `most` columns in."""
    first = _first_non_space(previous)
    return not MARKED_INDENTED_CODE.match(previous) and (first > most or not MARKED_BLOCK_START.match(previous, first))


def _first_non_space(text: str) -> int:
    """The index of a text's first character other than a space, or its length."""
    return len(text) - len(text.lstrip(" "))


def _quote_depth(line: str) -> int:
    """How many blockquote markers a line opens with, as Claude Code's lexer counts them (MARKED_QUOTE): a > after a
    tab or four spaces is no marker."""
    return _marked_quotes(line)[0]


def _marked_quotes(line: str) -> tuple[int, int]:
    """How many blockquote markers a line opens with, and where what follows them starts, each marker as MARKED_QUOTE
    takes it off."""
    depth = 0
    position = 0
    while marker := MARKED_QUOTE.match(line, position):
        depth += 1
        position = marker.end()
    return depth, position


def _ends_quote(line: str) -> bool:
    """Whether marked ends a blockquote at a line without its marker: one MARKED_QUOTE_END reads, or, up to three
    spaces in, an ATX heading or a fence of backticks whose info string holds none, as markdown_sections reads each."""
    if MARKED_QUOTE_END.match(line):
        return True
    text = line.lstrip(" ")
    if len(line) - len(text) > MAX_BLOCK_INDENT:
        return False
    fence = FENCE_RUN.match(text)
    return starts_heading(text) or (fence is not None and fence["marker"][0] == "`" and "`" not in fence["info"])


@dataclass
class _ListLines:
    """What Claude Code's lexer keeps in list items, set beside markdown_sections' walk (`_list_lines`): the item the
    walk places each line in (`holding`); each lazy line the lexer keeps, with the line its item opens on; each line
    the walk holds in an item, out past the lexer's, that the lexer does not keep; each line read raw from the line
    before as before this reading, as one the lexer keeps by its indentation that the walk holds in no item; each line
    the lexer keeps by its indentation, with its item; and each line the walk holds in no item where the lexer opens
    one, after an item it ended."""

    holding: list[ListItem | None]
    kept: dict[int, int] = field(default_factory=dict)
    dropped: set[int] = field(default_factory=set)
    followed: set[int] = field(default_factory=set)
    within: dict[int, _MarkedItem] = field(default_factory=dict)
    opened: set[int] = field(default_factory=set)


def _list_lines(lines: list[str]) -> _ListLines:
    """Which lines Claude Code's lexer keeps in a list item. Each item the walk opens is carried from its line to the
    lines after it, the outermost item at its quote depth when several open on one line, and each later line is
    judged as `_marked_verdict` reads it, so a lazy line is kept only where marked keeps it: not after a blank line in
    the item or an empty first line, nor after a line no lazy line continues. A line the walk holds in an item, out
    past the item's text, that no carried item keeps is dropped. An item Claude Code's lexer starts no list at
    (CLAUDE_NO_LIST) is not carried, nor are the lines it holds judged by it, and an item nested in it is carried as
    the outermost. After a line that ends a carried item, up to a blank line, a heading, or a line opening with a tag
    or a fence, a line opening with a list item marker outside any blockquote that the walk holds in no item is one
    the lexer opens an item at, as the walk reads a paragraph there that the lexer has ended, and it is carried too.
    Where the model is not exact, every line up to the next blank line is read as before, raw where it follows a raw
    line: after a line in fewer or more blockquotes than its item that no blockquote ends, a line holding two list
    markers, a quoted item CLAUDE_NO_LIST reads, and an item a fence, a thematic break, or a comment ends. A marker of
    another kind than the carried item's that CLAUDE_NO_LIST reads ends that item, and an item the walk does not open,
    at a marker a tab follows or at CLAUDE_EMPTY_ITEM, is carried as one opened after an ended item is. Each line is
    judged once and each item's
    outermost one found once, so the time is linear."""
    walk = _ListPass(lines)
    for index, line in enumerate(lines):
        if not walk.carry(index, line):
            walk.hold(index, line)
    return walk.found


class _ListPass:
    """The state of `_list_lines`' pass: the item carried from the line before, whether the lines since the last
    blank one are read as before, whether they follow a line that ended a carried item, the items the lexer opens no
    list at, and each walked item's outermost one and its marked reading, kept once found."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.found = _ListLines(document_items(lines).holding)
        self.carried: _MarkedItem | None = None
        self.as_before = False
        self.after_end = False
        self.unopened: set[ListItem] = set()
        self.outermost: dict[ListItem, ListItem] = {}
        self.readings: dict[ListItem, _MarkedItem] = {}

    def carry(self, index: int, line: str) -> bool:
        """Whether the item carried from the line before, or the reading as before, takes `line`."""
        if is_blank(line) or _ends_run(line):
            self.after_end = False
        if self.as_before:
            if not is_blank(line):
                self.found.followed.add(index)
                return True
            self.as_before = False
        carried = self.carried
        if carried is None:
            return False
        depth = _quote_depth(line)
        if depth != carried.quotes and not is_blank(line):
            if depth < carried.quotes and _ends_quote(line[_marked_quotes(line)[1] :]):
                return self._end(line)
            return self._read_as_before(index)
        verdict = _marked_verdict(carried, line)
        if verdict == ITEM_ENDED:
            return self._end(line)
        if verdict == READ_AS_BEFORE:
            return self._read_as_before(index)
        if verdict == LAZY_LINE:
            self.found.kept[index] = carried.start
            return True
        if verdict == IN_ITEM:
            self.found.within[index] = carried
        else:
            # Claude Code's lexer opens the list's next item there, or a new list right after this one, which it does
            # not start at a marker CLAUDE_NO_LIST reads.
            item = _marked_item(index, carried.holder, carried.quotes, carried.unquoted(line))
            if item.kind != carried.kind and CLAUDE_NO_LIST.fullmatch(carried.unquoted(line)):
                return self._end(line)
            self.carried = item
        if self.found.holding[index] is None:
            self.found.followed.add(index)
        return True

    def hold(self, index: int, line: str) -> None:
        """Start carrying the item the walk opens at `line`, or one the lexer opens there after an item it ended, or
        drop the line when the item the walk holds it in does not keep it so far out."""
        held = self.found.holding[index]
        if held is None:
            opens = self.after_end or _tab_after_marker(line) or CLAUDE_EMPTY_ITEM.fullmatch(line) is not None
            if opens and _quote_depth(line) == 0 and MARKED_ITEM_START.match(line):
                self.found.opened.add(index)
                self.carried = _marked_item(index, None, 0, line)
            return
        outer = self._outermost_of(held)
        if held.start == index:
            if outer.start == index and outer is not held:
                self._read_as_before(index)
                return
            if outer is held and CLAUDE_NO_LIST.fullmatch(held.unquoted(line)):
                # Inside a blockquote, the lexer's paragraph there may end where marked's would not.
                if held.quotes:
                    self._read_as_before(index)
                else:
                    self.unopened.add(held)
                return
            self.carried = self._reading(outer if outer.start == index else held)
            return
        if outer in self.unopened:
            return
        item = self._reading(outer)
        expanded = item.unquoted(line).replace("\t", MARKED_TAB)
        if expanded.strip() and _first_non_space(expanded) < item.column:
            self.found.dropped.add(index)

    def _end(self, line: str) -> bool:
        """End the carried item at `line`, which the lexer reads outside it."""
        self.carried = None
        self.after_end = not _ends_run(line)
        return False

    def _read_as_before(self, index: int) -> bool:
        self.carried = None
        self.as_before = True
        self.found.followed.add(index)
        return True

    def _outermost_of(self, item: ListItem) -> ListItem:
        """The outermost item at `item`'s quote depth that holds it, below any the lexer opens no list at, each item
        on the way recorded."""
        chain = []
        current = item
        while (known := self.outermost.get(current)) is None:
            chain.append(current)
            parent = current.parent
            if parent is None or parent.quotes != current.quotes or parent in self.unopened:
                known = current
                break
            current = parent
        for each in chain:
            self.outermost[each] = known
        return known

    def _reading(self, item: ListItem) -> _MarkedItem:
        reading = self.readings.get(item)
        if reading is None:
            reading = _marked_item(item.start, item, item.quotes, item.unquoted(self.lines[item.start]))
            self.readings[item] = reading
        return reading


def _tab_after_marker(line: str) -> bool:
    """Whether a tab follows a line's last list item marker, as on a line `_tab_item_lines` opens an item at."""
    prefix = _container_prefix(line)
    marker = _last_list_marker(prefix)
    return marker is not None and "\t" in prefix[marker.start() :]


def _ends_run(line: str) -> bool:
    """Whether a line ends the run of lines after an ended item in which `_list_lines` looks for an item the lexer
    opens: an ATX heading, or a line opening with a tag or a fence's run, as `_raw_lines` stops at a heading, HTML, or
    a fence's opener."""
    rest = line.lstrip(" \t")
    return _is_heading(line) or rest.startswith("<") or FENCE_RUN.match(rest) is not None


def _followed_headings(lists: _ListLines, underlines: dict[int, int]) -> set[int]:
    """The lines of each setext heading whose text opens on a line `_list_lines` reads as before right after a line
    the walk holds in a list item: Claude Code's lexer may keep that text in the item as lazy lines and read it raw,
    so they are read raw too, whatever the rule makes of them, reporting more where it reads a heading."""
    lines: set[int] = set()
    for underline, first in underlines.items():
        if first in lists.followed and first > 0 and lists.holding[first - 1] is not None:
            lines.update(range(first, underline + 1))
    return lines


def _raw_lines(lines: list[str], read: set[int], stops: set[int], html_ends: set[int], lists: _ListLines) -> set[int]:
    """The lines Claude Code reads raw, outside the lines `read` already places: each a list item holds, as
    markdown_sections' walk places one, but those `_list_lines` drops; each `_tab_item_lines` gives; each `_list_lines`
    opens an item at; and each line that is not blank after one of those, up to a line of `stops` or a fence's opener,
    that Claude Code's lexer keeps in the item, a lazy line marked's list rule keeps or one indented to the item's text
    that the walk holds in no item, or that `_list_lines` reads as before. A line after one `_list_lines` judges in no
    item, or an indented one `_tab_item_lines` takes, is read raw as before this reading, whatever it is. Claude Code
    reads a list item's text token as its raw text, code spans and markup included, besides its tokens. The stated
    limit, toward
    reporting: each line `_tab_item_lines` takes is read raw. A line right after one of `html_ends`, the last line of
    an HTML block or a block-level comment, that a list item marker opens starts an item too, which markdown_sections'
    walk, reading no HTML, reads as the HTML's paragraph's, and each line after it up to a blank one that the walk
    holds in no item is read raw from it."""
    holding = lists.holding
    taken = {index for index in range(len(lines)) if holding[index] is not None} - lists.dropped
    tab_lines = _tab_item_lines(lines)
    taken |= tab_lines | lists.opened
    unwalked = {
        end + 1 for end in html_ends if end + 1 < len(lines) and _last_list_marker(_container_prefix(lines[end + 1]))
    }
    taken |= unwalked
    judged = {index for index in range(len(lines)) if holding[index] is not None} | lists.followed | lists.opened
    judged |= set(lists.kept)
    # A line indented in an item whose marker a tab follows, which Claude Code's lexer may keep where the walk does
    # not, is followed as before, whatever the list pass makes of it.
    judged -= unwalked | {index for index in tab_lines if lines[index][:1] in (" ", "\t")}
    stops = stops | {fence.opener for fence in find_fences(lines)}
    for index in range(1, len(lines)):
        if (
            index - 1 in taken
            and index not in stops
            and (index - 1 not in judged or index in lists.kept or index in lists.followed)
            and not is_blank(lines[index - 1])
            and not is_blank(lines[index])
        ):
            taken.add(index)
    return taken - read


def _tab_item_lines(lines: list[str]) -> set[int]:
    """The lines Claude Code's lexer may keep in a list item whose marker a tab follows, as in "-\tInstall." with a
    line indented two spaces after it: CommonMark counts the tab to its next stop, so it keeps a later line in the item
    only from that stop on, where Claude Code's lexer keeps one indented just past the marker. Each line from the
    item's on, while each is blank, holds only blockquote and list item markers, or is indented at least as far as the
    item's last list marker ends, is taken, read broadly."""
    taken: set[int] = set()
    column: int | None = None
    for index, line in enumerate(lines):
        prefix = _container_prefix(line)
        marker = _last_list_marker(prefix)
        if marker is not None and "\t" in prefix[marker.start() :]:
            column = len(prefix[: marker.end()].expandtabs(TAB_STOP))
            taken.add(index)
        elif column is not None and (is_blank(line) or prefix == line or _indent(line) >= column):
            taken.add(index)
        else:
            column = None
    return taken


def _indent(line: str) -> int:
    """The columns of space before a line's first other character, tabs counted to their stops."""
    expanded = line.expandtabs(TAB_STOP)
    return len(expanded) - len(expanded.lstrip(" "))


def _heading_lines(lines: list[str], lists: _ListLines) -> tuple[set[int], dict[int, int]]:
    """The lines of each heading, which Claude Code reads by its tokens, never raw, and each setext underline with the
    line its text starts at: an ATX heading, after the blockquote and list item markers that hold it, and a setext
    heading, its underline (SETEXT_UNDERLINE) and its text, the lines above it up to a blank line, a thematic break,
    another heading's, or the line a blockquote or list item marker opens, that line included. The underline is one
    when it is in the same blockquotes as that text, since Claude Code's lexer reads a line in others as no underline
    of it, the text holds no lone tag, which marked's lheading refuses, and the underline stands at least as far in as
    the text, so that what holds the text holds it too, or, standing less far in, Claude Code's lexer keeps it in the
    list item that text is in (`_SetextText`). A list item, a list marker and a space or tab, is never an underline,
    nor is a line right after a thematic break. A line read as a setext heading's where Claude Code reads text is not
    read raw, but its tokens are still read. Each line is read once, the text's first line carried from the line
    before it, so the time is linear in the file's length."""
    headings: set[int] = set()
    underlines: dict[int, int] = {}
    texts = _SetextText(lines, lists)
    # For each line, the line a heading's text holding it would start at: itself when a blockquote or list item marker
    # opens it, or it starts the file or follows a blank line, a heading, or a thematic break, and otherwise the line
    # before it's.
    top: list[int] = []
    for index, line in enumerate(lines):
        opens = index == 0 or bool(_container_prefix(line).strip(" \t"))
        after_break = (
            index > 0
            and index - 1 not in headings
            and (_is_break(lines[index - 1]) or _held_break(lines, lists.holding[index - 1], index - 1))
        )
        top.append(
            index if opens or is_blank(lines[index - 1]) or index - 1 in headings or after_break else top[index - 1]
        )
        if _is_heading(line):
            headings.add(index)
            continue
        if (
            index == 0
            or after_break
            or index - 1 in headings
            or not SETEXT_UNDERLINE.fullmatch(line)
            or LIST_ITEM_LINE.fullmatch(line)
            or is_blank(lines[index - 1])
        ):
            continue
        first = top[index - 1]
        if texts.underlines(first, index):
            headings.update(range(first, index + 1))
            underlines[index] = first
    return headings, underlines


class _SetextText:
    """Whether a line underlines the text from a line above it (`_heading_lines`). Counts over the file's lines, made
    once, and one scan of the text being read, advanced as later lines ask, keep each question in constant time but
    for the lines the scan advances over, each once, since the text's first line never moves back."""

    def __init__(self, lines: list[str], lists: _ListLines) -> None:
        self.lines = lines
        self.lists = lists
        self.depths = [_quote_depth(line) for line in lines]
        # How many lone tags and lines opening a block stand before each line, and where each line's run of lines in
        # as many blockquotes starts.
        self.lone_tags = list(accumulate((_lone_tag(line) for line in lines), initial=0))
        self.openers = list(accumulate((_opens_block(line) for line in lines), initial=0))
        self.depth_runs: list[int] = []
        for index, depth in enumerate(self.depths):
            same = index > 0 and self.depths[index - 1] == depth
            self.depth_runs.append(self.depth_runs[index - 1] if same else index)
        self.scan = _TextScan(lines, lists, -1)

    def underlines(self, first: int, index: int) -> bool:
        """Whether the line at `index` underlines the text from `first`: never one Claude Code's lexer reads outside
        the list item it keeps the line before in, where that item has ended, and, as a lazy line, only one that
        MARKED_UNDERLINE reads as it stands in the item."""
        lines = self.lines
        lists = self.lists
        if self.lone_tags[index] > self.lone_tags[first] or _opens_with_bullet(lines[first]):
            return False
        if (
            (index - 1 in lists.kept or index - 1 in lists.within)
            and index not in lists.kept
            and index not in lists.within
        ):
            return False
        underline, text = _container_prefix(lines[index]), _container_prefix(lines[first])
        if underline.count(">") != text.count(">"):
            return False
        if len(underline.expandtabs(TAB_STOP)) >= len(text.expandtabs(TAB_STOP)):
            return True
        if self.scan.first != first:
            self.scan = _TextScan(lines, lists, first)
        if self._kept_lazily(first, index):
            lazy = MARKED_UNDERLINE.fullmatch(lines[index], _marked_quotes(lines[index])[1]) is not None
        else:
            lazy = self.scan.nested_lazy(index) and MARKED_UNDERLINE.fullmatch(self.scan.content(index)) is not None
        return lazy and not self.scan.too_indented(index)

    def _kept_lazily(self, first: int, index: int) -> bool:
        """Whether Claude Code's lexer keeps the underline as a lazy line of the item the text is in, with no line
        from the item's first to it opening a block, and each in the underline's blockquotes, as marked's lheading
        reads no text that holds a lazy line of a blockquote."""
        start = self.lists.kept.get(index)
        if start is None:
            return False
        low = min(first, start)
        return (
            self.openers[index] == self.openers[low]
            and self.depths[index - 1] == self.depths[index]
            and self.depth_runs[index - 1] <= low
        )


class _TextScan:
    """One scan of the text from `first`, for `_SetextText`: the most columns a line of it after the first, kept by
    its indentation, is indented; whether a lazy line of it is indented four columns, which marked's lheading reads as
    indented code its text does not hold; and, when `first` opens a list item nested in one that keeps every line of
    the text by its indentation, that nested item's reading of each line, on the outer item's text as marked slices
    it."""

    def __init__(self, lines: list[str], lists: _ListLines, first: int) -> None:
        self.lines = lines
        self.lists = lists
        self.first = first
        self.indented = first
        self.deepest = 0
        self.lazy_code = False
        self.judged = first
        self.outer = lists.within.get(first) if first >= 0 else None
        self.inner: _MarkedItem | None = None
        self.last = ""
        if self.outer is not None and self.outer.quotes == 0 and _quote_depth(lines[first]) == 0:
            content = self.content(first)
            if MARKED_ITEM_START.match(content):
                self.inner = _marked_item(first, None, 0, content)

    def too_indented(self, index: int) -> bool:
        """Whether a line of the text before the one at `index`, after its first, is one marked's lheading stops at as
        indented code: a lazy line four columns in, or another four columns past where the text's first line starts,
        each tab in it read as four spaces, as marked reads a line it keeps by its indentation."""
        while self.indented < index - 1:
            self.indented += 1
            line = self.lines[self.indented]
            if self.indented in self.lists.kept:
                self.lazy_code = self.lazy_code or _indent(line) >= 4
            else:
                self.deepest = max(self.deepest, _first_non_space(line.replace("\t", MARKED_TAB)))
        column = len(_container_prefix(self.lines[self.first]).expandtabs(TAB_STOP))
        return self.lazy_code or self.deepest >= column + 4

    def nested_lazy(self, index: int) -> bool:
        """Whether the item the text's first line opens keeps the line at `index` as a lazy line, every line before
        it kept, no line opening a block, and each kept by the outer item by its indentation."""
        while self.inner is not None and self.judged < index:
            self.judged += 1
            content = self.content(self.judged)
            if (
                self.lists.within.get(self.judged) is not self.outer
                or _quote_depth(self.lines[self.judged])
                or _opens_block(content)
            ):
                self.inner = None
                break
            self.last = _marked_verdict(self.inner, content)
            if self.last not in (IN_ITEM, LAZY_LINE):
                self.inner = None
        return self.inner is not None and self.judged == index and self.last == LAZY_LINE

    def content(self, index: int) -> str:
        outer = self.outer
        return self.lines[index].replace("\t", MARKED_TAB)[outer.column :] if outer is not None else self.lines[index]


def _opens_block(line: str) -> bool:
    """Whether a line, after the markers that hold it and any indentation, opens with what may start a block: a tag,
    a heading's #, or a fence's run, read broadly."""
    rest = line[len(_container_prefix(line)) :].lstrip(" \t")
    return rest.startswith(("<", "#")) or FENCE_RUN.match(rest) is not None


def _opens_with_bullet(line: str) -> bool:
    """Whether a line is only list item markers, its last one CLAUDE_NO_LIST reads, which opens no list to Claude
    Code's lexer, so the text of the item holding it opens with a marker and a space, which marked's lheading lets no
    setext heading's text do."""
    prefix = _container_prefix(line)
    marker = _last_list_marker(prefix)
    return prefix == line and marker is not None and CLAUDE_NO_LIST.fullmatch(prefix[marker.start() :]) is not None


def _lone_tag(line: str) -> bool:
    """Whether a line, after the markers that hold it, is a tag alone that marked's lheading lets no setext heading's
    text hold: three columns in at most where no marker holds it, any indentation inside a container counted out."""
    prefix = _container_prefix(line)
    if not prefix.strip(" \t") and len(prefix.expandtabs(TAB_STOP)) > 3:
        return False
    return MARKED_LONE_TAG.fullmatch(line[len(prefix) :].lstrip(" ")) is not None


def _is_break(line: str) -> bool:
    """Whether a line is a thematic break once the blockquote and list item markers holding it, and up to three
    spaces, are read (BLOCK_END_PREFIX): a run four columns in is a lazy line's text or indented code."""
    return BREAK_RUN.fullmatch(_after(BLOCK_END_PREFIX, line)) is not None


def _held_break(lines: list[str], item: ListItem | None, index: int) -> bool:
    """Whether a later line of a list item no blockquote holds is a thematic break in the item's text, up to three
    columns past where its text starts, as `- ---` is in the item `- a` holds on its next line, indented to its
    text: Claude Code's lexer reads the run, its marker included, as the item's break, which ends a paragraph."""
    if item is None or item.start == index or item.quotes:
        return False
    opening = lines[item.start][: item.after]
    line = lines[index].replace("\t", MARKED_TAB)
    if "\t" in opening or line[: item.after].strip(" "):
        return False
    rest = line[item.after :]
    text = rest.lstrip(" ")
    return len(rest) - len(text) <= MAX_BLOCK_INDENT and BREAK_RUN.fullmatch(text) is not None


def _after(prefix: re.Pattern[str], line: str) -> str:
    """What follows the part of a line `prefix`, which may match nothing, matches at its start."""
    match = prefix.match(line)
    return line[match.end() :] if match else line


def _is_heading(line: str) -> bool:
    """Whether a line is an ATX heading once the blockquote and list item markers holding it are read."""
    markers = re.match(CONTAINER_MARKERS, line)
    return starts_heading(line[markers.end() :] if markers else line)


def _paragraphs(lines: list[str], read: set[int], headings: set[int], loose: set[int]) -> list[list[tuple[int, int]]]:
    """Six readings of the runs of lines that may be one paragraph's, each run as its first and last line's index,
    outside the lines `read` places: the lines of each block markdown_sections' walk reads as prose, a paragraph, a
    list item, or a blockquote; each run of lines no `_ends_paragraph` line splits, a heading's ending one, since
    Claude Code's lexer may keep in one paragraph lines the walk splits, as a blockquote's line after a list item's, or
    those on either side of a blank line that holds a tab; those runs again with the lines of `loose` in them, the code
    lines that lexer may read as text; each of those without the code lines that open or end it; and the runs of the
    first two of those readings again without the lines of markers alone, each cut before a line `_starts_paragraph`
    matches, where that lexer may start a paragraph the walk continues. A run may hold
    several paragraphs, which only lets a span pair across them, and an import any reading finds is named, so reading
    too long a run reports more, never less."""
    in_blocks: list[tuple[int, int]] = []
    for block in blocks(lines):
        if block.kind in PROSE_BLOCKS:
            kept = {index for index in range(block.start, block.start + len(block.lines)) if index not in read}
            in_blocks.extend(run for run in _runs(kept) if run[1] > run[0])
    text = {
        index
        for index, line in enumerate(lines)
        if not _ends_paragraph(line) and not (index in headings and _is_heading(line))
    }
    alone = _runs(text - read)
    joined = _runs(text - (read - loose))
    # A run's first or last lines may be code for both lexers, which only a line after or before them makes unsure.
    trimmed = [_trimmed(run, read) for run in joined]
    # Claude Code's lexer ends a paragraph at a line of markers alone and before a list item a space follows, and a
    # list item before a fence-like line, so the runs are read again cut there.
    markers_alone = {index for index in text if _container_prefix(lines[index]) == lines[index]}
    cuts = {index for index in text if _starts_paragraph(lines[index])}
    readings = [alone, joined, trimmed] + [
        _cut(_runs({index for first, last in runs for index in range(first, last + 1)} - markers_alone), cuts)
        for runs in (alone, joined)
    ]
    return [in_blocks] + [[run for run in runs if run[1] > run[0]] for runs in readings]


def _starts_paragraph(line: str) -> bool:
    """Whether Claude Code's lexer may start a paragraph anew at a line: one whose first list item marker, after
    blockquote markers and spaces alone, a space follows, or one that opens, after its markers, as a fence would. Each
    part is read once, so the time is linear in the line's length."""
    quotes = QUOTE_MARKERS.match(line)
    if quotes is not None and SPACED_LIST_MARKER.match(line, quotes.end()):
        return True
    # Claude Code's lexer takes any run of three backticks or tildes as a fence's start there, whatever follows it.
    return FENCE_RUN.match(line[len(_container_prefix(line)) :].lstrip(" ")) is not None


def _last_list_marker(prefix: str) -> re.Match[str] | None:
    """The last list item marker a space or tab follows in a line's markers, found in one pass over them."""
    markers = list(LIST_MARKER_BEFORE_SPACE.finditer(prefix))
    return markers[-1] if markers else None


def _cut(runs: list[tuple[int, int]], cuts: set[int]) -> list[tuple[int, int]]:
    """The runs, each split before each of its lines that `cuts` holds."""
    pieces: list[tuple[int, int]] = []
    for first, last in runs:
        start = first
        for index in range(first + 1, last + 1):
            if index in cuts:
                pieces.append((start, index - 1))
                start = index
        pieces.append((start, last))
    return pieces


def _trimmed(run: tuple[int, int], read: set[int]) -> tuple[int, int]:
    """A run without the lines of `read` that open or end it, or an empty run, its last before its first."""
    first, last = run
    while first <= last and first in read:
        first += 1
    while last >= first and last in read:
        last -= 1
    return first, last


def _unsure_code(lines: list[str], code: set[int], *, ends_open: bool) -> set[int]:
    """The code lines Claude Code's lexer may read as text. Its lexer, marked, reads blockquotes, tabs before a line's
    text, and list items its own way, where markdown_sections reads them as CommonMark does, its walk opening no item
    at a list marker alone, and its fence interrupts a paragraph only when a line break follows it, which a
    blockquote's last line or a file's unended last line lacks. So each run of code lines is unsure when a line of it,
    or of the lines before and after it up to the nearest blank line, is a blockquote's, holds a tab before its text,
    or is a list marker alone (`_unsure_line`), the body of a fence that opens at its line's start excepted, since no
    container holds it and its lines are the fence's whatever they hold. A run of indented code reads the lines before
    it past the blank lines that open it too, since what it continues there is read the two ways. A run is unsure also
    when it opens on the file's last line and no line break ends the file, or when only blank lines that hold a tab
    stand between it and the text before it (`_after_tab_blank`). The reading is broad, so a code block that
    both lexers read as code may be set apart, reporting more rather than less. Each line is read once and each run
    in constant time from what the lines before it hold, so the time is linear in the file's length."""
    count = len(lines)
    fences = find_fences(lines)
    openers = {fence.opener for fence in fences}
    plain = {index for fence in fences if not _container_prefix(lines[fence.opener]) for index in fence.body()}
    # For each line, the first line of the lines that are not blank that it ends, or its own index when it is blank;
    # the last line that is not blank before it, or -1; and how many lines before it are unsure ones.
    stretch_start = list(range(count))
    last_text = [-1] * (count + 1)
    marked = [0] * (count + 1)
    for index, line in enumerate(lines):
        blank = is_blank(line)
        if not blank and index > 0 and not is_blank(lines[index - 1]):
            stretch_start[index] = stretch_start[index - 1]
        last_text[index + 1] = last_text[index] if blank else index
        marked[index + 1] = marked[index] + (not blank and index not in plain and _unsure_line(line))
    stretch_stop = list(range(1, count + 1))
    for index in range(count - 2, -1, -1):
        if not is_blank(lines[index]) and not is_blank(lines[index + 1]):
            stretch_stop[index] = stretch_stop[index + 1]
    unsure: set[int] = set()
    for first, last in _runs(code):
        # A fence reads the lines right before it; indented code reads past the blank lines that open it too.
        before = last_text[first] if first not in openers or last_text[first] == first - 1 else -1
        start = stretch_start[before] if before >= 0 else first
        stop = stretch_stop[last + 1] if last + 1 < count and not is_blank(lines[last + 1]) else last + 1
        if (
            marked[stop] - marked[start]
            or (ends_open and first == count - 1)
            or (first not in openers and _after_tab_blank(lines, first))
        ):
            unsure.update(range(first, last + 1))
    return unsure


def _ends_paragraph(line: str) -> bool:
    """Whether a line ends a paragraph for Claude Code's lexer: a blank line, unless it holds a tab, which that lexer
    reads as a paragraph's line."""
    return is_blank(line) and "\t" not in line


def _after_tab_blank(lines: list[str], first: int) -> bool:
    """Whether the lines before `first` are blank, one of them at least, each holding a tab, and a line that is not
    blank stands before them, so that Claude Code's lexer reads the line at `first` as that line's paragraph's."""
    index = first - 1
    while index >= 0 and is_blank(lines[index]) and not _ends_paragraph(lines[index]):
        index -= 1
    return index < first - 1 and index >= 0 and not is_blank(lines[index])


def _container_prefix(line: str) -> str:
    """The blockquote and list item markers, with the spaces and tabs around them, that open a line."""
    markers = re.match(CONTAINER_MARKERS, line)
    return markers.group() if markers else ""


def _unsure_line(line: str) -> bool:
    """Whether a blockquote marker or a tab stands before a line's text, or the line is a list marker alone."""
    prefix = _container_prefix(line)
    return ">" in prefix or "\t" in prefix or BARE_LIST_MARKER.fullmatch(line) is not None


def _runs(indexes: set[int]) -> list[tuple[int, int]]:
    """Each run of consecutive indexes in `indexes`, as its first and last."""
    runs: list[tuple[int, int]] = []
    for index in sorted(indexes):
        if runs and runs[-1][1] == index - 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def _merged_imports(readings: list[_Reading]) -> tuple[list[str], list[str]]:
    """The paths of the imports a line's readings find, merged by the column of each @, in order: those placed, where
    every reading that finds the import places it and gives one path, and no complete reading finds none there; and
    every path the others may load as."""
    placed: list[str] = []
    unsettled: list[str] = []
    for column in sorted({column for reading in readings for column in (*reading.placed, *reading.unsure)}):
        paths: list[str] = []
        sure = all(column in reading.placed for reading in readings if reading.complete)
        for reading in readings:
            if column in reading.placed:
                paths.append(reading.placed[column])
            if column in reading.unsure:
                paths += reading.unsure[column]
                sure = False
        paths = list(dict.fromkeys(paths))
        if sure and len(paths) == 1:
            placed += paths
        else:
            unsettled += paths
    return placed, unsettled


def _all_imports(prose: str) -> list[str]:
    """Every path an import in a line's prose inside HTML may load as, where whether any loads is unknown anyway, in
    order: read by the inline lexer and read raw."""
    placed, unsettled = _merged_imports([_inline_imports(prose, {}, frozenset()), _raw_reading(prose)])
    return placed + unsettled


def _html_and_code(
    lines: list[str], comments: list[tuple[int, int]], lists: _ListLines, underlines: dict[int, int]
) -> tuple[set[int], set[int], list[tuple[int, int]], list[tuple[int, int]]]:
    """The lines of the code blocks (`_code_lines`), those of the HTML blocks other than a comment's, and the comments
    as block-level ones and the others (`_html_comments`). The code blocks are read again with each line an HTML block
    holds, a block-level comment's included, and each later line of any other comment, read as no fence, and the HTML
    blocks are read again past them, with only the block-level comments taken out, as a comment within a line hides no
    block's start, until a reading places the blocks where the one before it did. Each reading also finds the lines
    after which no paragraph is open (`_block_ends`), where a lone tag may start a block at a line TAG_LINE reads that
    neither markdown_sections' walk nor Claude Code's lexer keeps in a list item (`_list_lines`). Whether a line is
    code or a block's depends only on the lines above it, so each reading settles the lines up to the first it places
    anew. The stated limit: each reading settles the HTML blocks only up to the first it places anew, so a file may
    need a reading per block; past READING_LIMIT readings, a file's remaining imports inside or after HTML are named in
    the INFO, every line from the first the last reading placed anew being read as an HTML block's (`_unsettled`)."""
    joined = "\n".join(lines)
    starts = line_starts(joined)
    continued = {
        line
        for start, end in comments
        for line in range(line_index(starts, start) + 1, line_index(starts, end - 1) + 1)
    }
    top_level = {
        index
        for index, line in enumerate(lines)
        if lists.holding[index] is None
        and TAG_LINE.match(line)
        and index not in lists.kept
        and index not in lists.followed
    }
    held: set[int] = set()
    block: list[tuple[int, int]] = []
    code: set[int] = set()
    html: set[int] = set()
    first_unsettled = 0
    for _ in range(READING_LIMIT):
        code = _code_lines(lines, held, continued)
        ends = _block_ends(lines, code, held, underlines)
        comment_ends = {line_index(starts, end - 1) for _, end in block}
        # A comment's characters are written as one that starts no HTML block, so a line it fills is no blank one.
        html = _html_block_lines(
            _blanked(joined, block, "-").split("\n"), code, {end + 1 for end in ends | comment_ends}, top_level
        )
        html_ends = {index for index in html if index + 1 not in html}
        found_block, inline = _html_comments(lines, starts, comments, html, ends | html_ends | comment_ends)
        found = html.union(
            *(range(line_index(starts, start), line_index(starts, end - 1) + 1) for start, end in found_block)
        )
        if found == held and found_block == block:
            return code, html, block, inline
        first_unsettled = min(held ^ found | {line_index(starts, start) for start, _ in set(block) ^ set(found_block)})
        held, block = found, found_block
    return _unsettled(len(lines), first_unsettled, code, html, block, comments, starts)


def _block_ends(lines: list[str], code: set[int], html: set[int], underlines: dict[int, int]) -> set[int]:
    """The lines after which Claude Code's lexer has no paragraph open, outside code and HTML: an ATX heading, after
    the blockquote and list item markers that may hold it and up to three spaces (BLOCK_END_PREFIX, or after a
    paragraph's line INTERRUPTING_END_PREFIX), a thematic break, and a setext underline `_heading_lines` places whose
    text holds no ATX heading, code, or HTML."""
    ends: set[int] = set()
    for index, line in enumerate(lines):
        if index in code or index in html:
            continue
        opening = index == 0 or is_blank(lines[index - 1]) or index - 1 in ends
        rest = _after(BLOCK_END_PREFIX if opening else INTERRUPTING_END_PREFIX, line)
        first = underlines.get(index)
        if (
            (not rest.startswith(" ") and starts_heading(rest))
            or BREAK_RUN.fullmatch(rest)
            or THEMATIC_BREAK.fullmatch(_after(QUOTE_PREFIX, line))
            or (
                first is not None
                and UNDERLINE_RUN.fullmatch(rest)
                and not any(_is_heading(lines[at]) or at in code or at in html for at in range(first, index))
            )
        ):
            ends.add(index)
    return ends


def _unsettled(
    count: int,
    first: int,
    code: set[int],
    html: set[int],
    block: list[tuple[int, int]],
    comments: list[tuple[int, int]],
    starts: list[int],
) -> tuple[set[int], set[int], list[tuple[int, int]], list[tuple[int, int]]]:
    """The last of readings that never settled, failing toward reporting: up to `first`, the first line it placed
    anew, it is settled and kept, and from there on each line is read as an HTML block's, which `read_claude_imports`
    reads before code, and each comment that starts there as within a line, so every import there is named as
    unknown."""
    kept = [span for span in block if line_index(starts, span[0]) < first]
    return code, html | set(range(first, count)), kept, [span for span in comments if span not in kept]


def _code_lines(lines: list[str], held: set[int], continued: set[int]) -> set[int]:
    """The code blocks' lines where two readings agree, each reading a later line of a comment as text, after the
    blockquote and list item markers that hold it, and each line of an HTML block, `held`, either as a heading, a
    one-line block that ends a paragraph and takes no lazy line as an HTML block does, so a list item may start after
    it, or as text, as Claude Code's lexer reads a line CommonMark places after an HTML block, so an indented line may
    continue it. Either reading alone would read code that the other does not and Claude Code may read as text, so a
    line is code only where both do, and its import is named rather than passed over."""
    readings = []
    for stand_in in (HEADING_STAND_IN, HTML_TEXT):
        read = []
        for index, line in enumerate(lines):
            if is_blank(line) or (index not in held and index not in continued):
                read.append(line)
                continue
            markers = re.match(CONTAINER_MARKERS, line)
            read.append((markers.group() if markers else "") + (stand_in if index in held else HTML_TEXT))
        readings.append(code_block_lines(read))
    return readings[0] & readings[1]


def _html_comments(
    lines: list[str], starts: list[int], spans: list[tuple[int, int]], html: set[int], ends: set[int]
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """The comments hidden_comments reads, as block-level ones and the others. A comment is block-level when its <!--
    starts a line no other HTML block holds, as BLOCK_COMMENT_PREFIX, after a blank line or one of `ends`, after which
    no paragraph is open (`_block_ends`), or as INTERRUPTING_COMMENT_PREFIX after any other line, with no later line
    that SETEXT_UNDERLINE reads, reads what stands before it, so it opens an HTML block, and each of its later lines
    stays inside what holds it (`_held_on`), so the block runs to its -->. Any other comment, a second one on a
    block-level comment's line among them, is within a line, and so is one a reading cannot place, so that its import
    is reported as unknown rather than skipped."""
    block: list[tuple[int, int]] = []
    inline: list[tuple[int, int]] = []
    for start, end in spans:
        index = line_index(starts, start)
        written = lines[index][: start - starts[index]]
        before = written.expandtabs(TAB_STOP)
        last = line_index(starts, end - 1)
        if index == 0 or is_blank(lines[index - 1]) or index - 1 in ends:
            opens = BLOCK_COMMENT_PREFIX.fullmatch(before) is not None
        else:
            opens = INTERRUPTING_COMMENT_PREFIX.fullmatch(written) is not None and not any(
                SETEXT_UNDERLINE.fullmatch(line) for line in lines[index + 1 : last + 1]
            )
        if index not in html and opens and _held_on(lines[index + 1 : last + 1], before):
            block.append((start, end))
        else:
            inline.append((start, end))
    return block, inline


def _held_on(later: list[str], before: str) -> bool:
    """Whether each later line of a block-level comment stays inside the blockquotes and list items holding its first,
    `before` being what stands before its <!--, tabs expanded: each line opens with a marker of each blockquote, and is
    blank or starts no nearer the line's start than the <!--, as far in as a list item needs at least. An HTML block
    takes no lazy line, so a line outside ends the block there, and the lines after it are no comment's."""
    for line in later:
        rest = line.expandtabs(TAB_STOP)
        for _ in range(before.count(">")):
            marker = QUOTE_CONTINUATION.match(rest)
            if marker is None:
                return False
            rest = rest[marker.end() :]
        if not is_blank(rest) and len(line.expandtabs(TAB_STOP)) - len(rest.lstrip(" ")) < len(before):
            return False
    return True


def _html_block_lines(lines: list[str], code: set[int], after: set[int], top_level: set[int]) -> set[int]:
    """The indexes of the lines of each HTML block other than a comment's, as `HTML_BLOCK_STARTS` reads one, from its
    first line to the line that ends it, or the file's end. A line a code block holds starts none, and a block that does
    not run to a blank line starts only where no paragraph is open: after a blank line, a code block's line, or at the
    file's start, and, at a line of `top_level` that CLAUDE_LONE_TAG reads, at a line of `after` or right after another
    HTML block."""
    held: set[int] = set()
    index = 0
    while index < len(lines):
        line = lines[index]
        opens = index == 0 or is_blank(lines[index - 1]) or index - 1 in code
        start = next(
            (
                (opener, closer)
                for opener, closer, interrupts in HTML_BLOCK_STARTS
                if (interrupts or opens) and opener.match(line)
            ),
            None,
        )
        if (
            start is None
            and not opens
            and index in top_level
            and (index in after or index - 1 in held)
            and CLAUDE_LONE_TAG.match(line)
        ):
            start = (CLAUDE_LONE_TAG, None)
        if start is None or index in code:
            index += 1
            continue
        closer = start[1]
        following = range(index + 1, len(lines))
        if closer is None:
            last = next((after - 1 for after in following if is_blank(lines[after])), len(lines) - 1)
        else:
            last = next((at for at in range(index, len(lines)) if closer.search(lines[at])), len(lines) - 1)
        held.update(range(index, last + 1))
        index = last + 1
    return held


def _comment_parts(text: str, spans: list[tuple[int, int]]) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Each comment's delimiters, its <!-- and the --> it ends with, and its inside, between them. A comment left open
    runs to the end of the text and has no -->, and the empty forms <!--> and <!---> have no inside."""
    delimiters: list[tuple[int, int]] = []
    insides: list[tuple[int, int]] = []
    for start, end in spans:
        inside = start + len(COMMENT_OPENER)
        inside_end = max(inside, start + len(text[start:end].removesuffix(COMMENT_CLOSER)))
        delimiters += [(start, inside), (inside_end, end)]
        insides.append((inside, inside_end))
    return delimiters, insides


def _between(spans: list[tuple[int, int]], length: int) -> list[tuple[int, int]]:
    """The stretches of a text of `length` characters outside every span, the spans in order and apart."""
    bounds = [0, *(bound for span in spans for bound in span), length]
    return list(zip(bounds[::2], bounds[1::2], strict=True))


def _import_path(written: str) -> str | None:
    """The path Claude Code loads for what is written after an @ up to where its text token ends: what follows a # is
    dropped and each escaped space read as a space, or None when it starts as no path Claude Code loads."""
    path = written.split("#", 1)[0].replace("\\ ", " ")
    return path if IMPORT_START.match(path) else None


def _as_written(path: str) -> str:
    """An import as a CLAUDE.md spells it: each space its path holds escaped, as Claude Code reads it, and each
    control character or line separator written as its escape (`_escaped`), so the line stays one plain line."""
    return "@" + _escaped(path.replace(" ", "\\ "))


def _escaped(text: str) -> str:
    """`text` with each character flat_text's LINE_UNSAFE matches written as Python writes it in a string literal,
    such as \\x00 or \\x1b."""
    return LINE_UNSAFE.sub(lambda found: "".join(repr(char)[1:-1] for char in found.group()), text)


def _claude_memory(root: Path) -> list[Finding]:
    """Each CLAUDE.md Claude Code loads at launch: its length against the memory page's target, and its imports, which
    load with it."""
    findings: list[Finding] = []
    for rel in (*CLAUDE_MD_FILES, CLAUDE_LOCAL_MD):
        text = read_text_or_none(root, root / rel)  # the inventory reports each one it cannot read as an ERROR
        if text is None:
            continue
        findings.extend(_length_finding(rel, text))
        read = read_claude_imports(text)
        imports = read.loaded
        if read.in_html:
            findings.append(
                Finding(
                    "INFO",
                    "claude-memory",
                    rel,
                    message=f"Holds {', '.join(_as_written(name) for name in read.in_html)} inside HTML other than a "
                    "block-level comment, where the memory page does not say whether an import loads, so whether "
                    "each loads is unknown and it was not examined; move it out of the HTML to import it, or into a "
                    "code span to keep it literal",
                )
            )
        if read.in_unsure_markup:
            findings.append(
                Finding(
                    "INFO",
                    "claude-memory",
                    rel,
                    message=f"Holds {', '.join(_as_written(name) for name in read.in_unsure_markup)}, the paths an "
                    "import may load as where the audit's readings of the Markdown around it disagree, as with "
                    "emphasis that runs across lines, a bracket that may be a reference link, text after a comment's "
                    "-->, or markup nested too deep to read, so whether each loads is unknown and it was not examined; "
                    "write the import apart from *, _, [, and HTML to import it",
                )
            )
        if read.in_unsure_code:
            findings.append(
                Finding(
                    "INFO",
                    "claude-memory",
                    rel,
                    message=f"Holds {', '.join(_as_written(name) for name in read.in_unsure_code)} on a line read as "
                    "code where Claude Code's lexer may read text, as a blockquote, a tab before a line's text, a list "
                    "marker alone, or a last line no line break ends stands in or beside its code block, so whether "
                    "each loads is unknown and it was not examined; move it out of the code block to import it",
                )
            )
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
        findings.extend(_missing_imports(root, rel, imports))
    return findings


def _length_finding(rel: str, text: str) -> list[Finding]:
    lines = len(text_lines(text))
    if lines <= CLAUDE_MD_TARGET_LINES:
        return []
    return [
        Finding(
            "WARNING",
            "claude-memory",
            rel,
            message=f"{lines} lines, over the {CLAUDE_MD_TARGET_LINES} lines Claude Code's memory page targets; "
            "longer files consume more context and reduce adherence",
        )
    ]


def _missing_imports(root: Path, rel: str, imports: list[str]) -> list[Finding]:
    """A relative import that names a path, resolving inside the repository to no file. A name with no folder,
    extension, or space, such as a handle, is not taken for a path; a space comes only from an escaped one, which
    only a path holds. An import outside the repository is not read. A path
    holding a control character or a line separator, such as NUL, which no file name can hold and the probe would
    raise on, or ESC, is reported as not examined before anything looks for it, its characters escaped."""
    findings: list[Finding] = []
    for name in imports:
        if name.startswith(("~", "/")) or not ("/" in name or "." in name or " " in name):
            continue
        if LINE_UNSAFE.search(name):
            message = (
                f"Import {_as_written(name)} names a path holding a control character or a line separator, so it "
                "was not examined and whether it loads is unknown"
            )
            findings.append(Finding("WARNING", "claude-memory", rel, message=message))
            continue
        target = (root / rel).parent / name
        try:
            if leaves_root(root, target) or anything_at(root, target):
                continue
        except OSError as error:
            message = (
                f"Import {_as_written(name)} names a path that could not be examined, so whether it loads is unknown: "
                f"{error}"
            )
            findings.append(Finding("WARNING", "claude-memory", rel, message=message))
            continue
        message = f"Import {_as_written(name)} names no file, so nothing loads for it"
        if IMPORT_TRAILING_PUNCTUATION.search(name):
            message += (
                "; Claude Code reads an import to the next space a backslash does not escape, so the "
                f"'{name[-1]}' it ends with is part of its path"
            )
        findings.append(Finding("WARNING", "claude-memory", rel, message=message))
    return findings


def _claude_rules(root: Path) -> list[Finding]:
    """Each rule under .claude/rules, found recursively as the memory page says: unconditional, or scoped by the
    globs its paths frontmatter lists."""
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
        findings.extend(_length_finding(rel, text))
        findings.extend(_rule_scope(root, path, rel, text))
    return findings


def _rule_scope(root: Path, path: Path, rel: str, text: str) -> list[Finding]:
    if not text.startswith("---"):
        values: dict[str, FrontmatterValue] = {}
        problems: list[Finding] = []
    else:
        values, problems = _frontmatter(root, path)
        for problem in problems:
            problem.path, problem.check = rel, "claude-memory"
    if "paths" not in values:
        return [*problems, Finding("INFO", "claude-memory", rel, message="Rule without paths: loads at launch")]
    globs = values["paths"]
    if isinstance(globs, list) and globs and all(globs):
        return [*problems, Finding("INFO", "claude-memory", rel, message=f"Rule scoped to {', '.join(globs)}")]
    return [
        *problems,
        Finding(
            "WARNING",
            "claude-memory",
            rel,
            message="paths should be a YAML list of glob patterns, as the memory page gives it",
        ),
    ]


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
    event_types={},
    unsupported_outcomes={},
    short_timeout_events=frozenset({"SessionEnd", "Interrupt"}),
    # "SessionEnd and Interrupt use 1 second by default and support up to 3 seconds."
    timeout_limits={"SessionEnd": 3, "Interrupt": 3},
    long_timeout_types=frozenset({"command", "mcp_tool"}),
    on_failure=False,
    guard_events=frozenset({"PreToolUse", "PermissionRequest", "UserPromptSubmit", "Stop"}),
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
# The configuration reference says not to combine default_permissions with either of these.
CODEX_LEGACY_SANDBOX = {"sandbox_mode": "sandbox_mode", "sandbox_workspace_write": "a [sandbox_workspace_write] table"}


def check_codex(root: Path) -> list[Finding]:
    """Codex's project configuration under .codex: the settings of config.toml, and its hooks, custom agents, and
    rules, each of which Codex loads once the project's .codex layer is trusted."""
    return [*_codex_settings(root), *_codex_hooks(root), *_codex_agents(root), *_codex_rules(root)]


def _codex_settings(root: Path) -> list[Finding]:
    """The session settings of .codex/config.toml the configuration reference retires or says not to combine: a
    retired approval_policy, and default_permissions beside sandbox_mode or a [sandbox_workspace_write] table. Its
    profiles are not read, since the reference says Codex ignores profiles in a project's config. check_mcp reports a
    config.toml that does not parse."""
    config = _codex_config(root)
    findings: list[Finding] = []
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


def _codex_files(root: Path, folder: str, pattern: str) -> Listing:
    """The files directly in one of Codex's folders that match `pattern`, or none when there is no such folder.
    Raises OSError for one that cannot be examined or listed, or a file in its place, which the inventory reports."""
    directory = root / folder
    if not folder_at(root, directory):
        return Listing()
    return regular_files(root, list_directory(root, directory, pattern))


def _codex_agents(root: Path) -> list[Finding]:
    """Each custom agent TOML file: one that does not parse, a required field it lacks, and a session setting it
    sets that Codex ignores there."""
    try:
        listing = _codex_files(root, CODEX_AGENTS, "*.toml")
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
        listing = _codex_files(root, CODEX_RULES, "*.rules")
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
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "prefix_rule":
                findings.extend(
                    Finding(severity, "codex-rule", rel, node.lineno, message)
                    for severity, message in _prefix_rule_problems(node)
                )
    return findings


def _literal(node: ast.expr | None) -> Any:
    """A node's literal value, or the node itself when it is not a literal."""
    if node is None:
        return None
    try:
        return python_reader.literal(node)
    except python_reader.CONTENT_ERRORS:
        return node


def _prefix_rule_problems(call: ast.Call) -> list[tuple[str, str]]:
    keywords = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}
    pattern = _literal(keywords.get("pattern"))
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
# Check 7: Behavioral constraints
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
    findings: list[Finding] = []
    claude_md = claude_md_text(root)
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
# Check 8: Ownership tracking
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
# Check 9: User-authored collisions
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


def check_limitations(root: Path, manifest: dict[str, Any]) -> list[Finding]:
    """Report each documented static-audit limitation this repository actually hits."""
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
    for directory in (".github/skills", ".github/agents"):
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
    root = examined_root(root)
    result = AuditResult(repository=root.name)

    # Step 1: Inventory
    result.findings.extend(check_inventory(root))
    _authority_and_checks(root, result)
    result.findings = _left_to_reading_check(_one_unread_error_per_path(_one_finding_per_link(result.findings)))
    return result


# The fixed files whose own check asks whether the file is there inside the handler that reports its read failure, so
# its ERROR names every failure the inventory's examination of the file meets: a stat that fails, or a folder or
# anything else in the file's place.
SELF_REPORTED_FILES: frozenset[str] = frozenset({*MCP_JSON_FILES, CODEX_CONFIG, CLAUDE_SETTINGS, CODEX_HOOKS_FILE})


def _left_to_reading_check(findings: list[Finding]) -> list[Finding]:
    """The findings without the inventory's ERROR at one of SELF_REPORTED_FILES its own check reported as an ERROR,
    so the path is reported once, by the check that reads it. Where that check did not run, as when the authority is
    not conforming, the inventory's ERROR stays, so the file is never passed by."""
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


def _authority_and_checks(root: Path, result: AuditResult) -> None:
    """Classify the authority into `result`, then add the findings of checks 3 to 12 when it is conforming."""
    # Step 2: Authority classification
    classification, manifest, authority_findings = classify_authority(root)
    result.authority = classification
    result.findings.extend(authority_findings)

    # Steps 3-9 only apply to conforming repos
    if classification != "conforming":
        return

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

    # Step 5: MCP configuration
    result.findings.extend(check_mcp(root, manifest or {}))

    # Step 6: Instruction layering, over the scope the repository's files show when nothing declares one. The
    # collision check below keeps to a declared scope: it guards a generator's writes, and without one nothing writes.
    layering_scope = derive_file_scope(root) if result.scope_status == "file-derived" else manifest or {}
    result.findings.extend(check_instruction_layering(root, layering_scope))

    result.findings.extend(check_copilot_configuration(root, manifest or {}))
    result.findings.extend(check_claude_code(root))
    result.findings.extend(check_codex(root))

    # Step 7: Behavioral constraints
    result.findings.extend(check_behavioral_constraints(root))

    # Step 8: Ownership tracking
    if manifest:
        result.findings.extend(check_ownership(root, manifest))

    # Step 9: User-authored collisions
    result.findings.extend(check_collisions(root, manifest or {}))

    result.findings.extend(check_limitations(root, manifest or {}))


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


def format_relay(result: AuditResult, sources: dict[str, tuple[Source, ...]] | None = None) -> str:
    """The report the skill relays as printed: the authority and scope, the RESULT and SUMMARY lines, a FINDING line
    for each finding `relayed` keeps, and with `sources` a SOURCE line for each source of a check the findings name.
    Every field the repository controls is plain text on its line, through flat_text, never a character entity."""
    lines = [
        fact_line("REPOSITORY", result.repository),
        fact_line("AUTHORITY", result.authority),
        fact_line("SCOPE", _validated_scope_status(result.scope_status)),
        f"RESULT {result.result}",
    ]
    sorted_findings = result.sorted_findings()
    lines += summary_lines(sorted_findings)
    lines += [
        fact_line("FINDING", f.severity, f.check, f.path or "", "" if f.line is None else f.line, f.message)
        for f in sorted_findings
        if relayed(f)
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
        "authority": result.authority,
        "scopeStatus": _validated_scope_status(result.scope_status),
        "exitCode": result.exit_code,
        "findings": [asdict(f) for f in result.sorted_findings()],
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
    return None if checkout else f"{root} is not a Git repository (no .git found)"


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
        default=Path.cwd(),
        help="repository root (defaults to current directory)",
    )
    args = parser.parse_args()
    # A root holding `..` is made absolute with each `..` taken as text before a reader is bound to it, since the reader
    # refuses a `..` that climbs above its tree; any other spelling is kept as given.
    root = lexical_absolute(args.root) if ".." in args.root.parts else args.root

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
