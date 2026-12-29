"""Resolve a repository's reviewer from its configuration, and inspect the review skill it names.

A repository reviewer is configured in one of three ways:

    manifest_path   a manifest committed to the repository (read from the trusted commit)
    skill+manifest  the repository's review skill, run through a manifest kept outside the repository
    skill           the repository's review skill run as one entrypoint reviewer, which is correct only when
                    the skill does not start subagents of its own (a subagent cannot start subagents)

Inspection is deterministic: it reads the skill's frontmatter for the tools it may use and its text for
explicit signs that it starts subagents, and reports the evidence rather than guessing. A repository agent's name is
such a sign wherever it appears as a whole word, unless the name is a plain word (`review`, `Security`): then it
counts only where the text names an agent, in a code span, followed by "agent", or on a line that also delegates.

The repository files a skill names are its references. A Markdown link's destination is resolved as GitHub and Claude
Code resolve it, through ejryan89-skill-core's link_targets: from the skill file's folder, `./` included, so
`[rules](references/rules.md)` in `.claude/skills/review/SKILL.md` names `.claude/skills/review/references/rules.md`,
and from the repository root when it starts with `/`. A path written bare in prose or in a code span has no folder of
its own and is read from the repository root the reviewer works in, a leading `./` read as that root. An inline link
or a definition is read only through its destination: a path its text repeats, as in `[docs/rules.md](docs/rules.md)`,
is not read again as prose. An inline link that does not close, its title never closing or no `)` following it, is
passed over only at its destination, so a path after it is still read. Limits, as link_targets states them: a
reference link's text, as in `[text][label]`, `[text][]`, or `[label]`, is still read as prose; a definition's line is
passed over whole, text after its title included; and an inline link with text after its title is passed over to the
next `)`.

A reviewer file's frontmatter is read by ejryan89-skill-core's strict frontmatter reader. A block it cannot read is a
contract fault that fails the review, never a grant guessed from a lenient parse.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import frontmatter
from flat_text import flat_text
from git_client import Runner, subprocess_runner
from link_destinations import Destination, link_destinations
from link_targets import Cover, link_spans, link_target
from markdown_sections import code_block_lines, code_spans
from prose_paths import PROSE_PATH
from review_config import default_manifest_path
from review_runtime import (
    ADAPTER_PROTOCOL_VERSION,
    RuntimeContractError,
    _read_git_file,
    _run_git,
    has_undecodable,
    load_manifest_from_commit,
    load_manifest_from_file,
    validate_adapter_manifest,
)
from text_lines import text_lines

# Readers of one line's code spans, each on a unit read alone or a line its own walk read as prose, where
# markdown_sections' prose_code_spans, the one reader of a document's spans, gives no column or masked line.
LANGUAGE_READER_ALLOWED = {
    "_names_agent": (
        "reads the spans of one line of a reviewer's body that markdown_sections' code_block_lines reads as prose; "
        "inspect_skill reads a code block's line with no spans"
    ),
    "_path_tokens": (
        "reads each span's columns against the bare paths of one line of a reviewer's body that code_block_lines "
        "reads as prose; inspect_skill reads a code block's line with no spans"
    ),
}

DELEGATION_TOOLS = {"agent", "task"}
DELEGATION_TEXT = re.compile(
    r"\bsub-?agents?\b|\bsubagent_type\b|\b(?:Agent|Task) tool\b|\bspawn(?:s|ed|ing)?\b", re.IGNORECASE
)
# Wording that, on the same line, makes a plain-word agent name a reference to that agent.
# The first word of a line that starts something is the one an agent is looked for after, so the line is read once.
_STARTS = r"(?:start|launch|run|dispatch|invoke)"
DELEGATION_PHRASE = re.compile(
    rf"\bdelegat(?:e|es|ed|ing|ion)\b|\A(?:(?!\b{_STARTS}).)*+{_STARTS}\w*+\b.*\bagents?\b", re.IGNORECASE
)
AGENT_WORD = re.compile(r"\s+(?:sub-?)?agents?\b", re.IGNORECASE)
PLAIN_WORD = re.compile(r"[A-Za-z][a-z]*")
# A path named in a code span or written bare in prose, read from the repository root; an inline link or a definition is
# read only through its destination, by link_destinations, resolved from the skill's folder through link_targets, and
# neither its text nor its destination is a bare path, within the limits the module docstring states. A code span, as
# markdown_sections' code_spans pairs whole backtick runs, names a path when its whole text has no space or backtick;
# a bare path is read anywhere outside such a span, inside a span that holds a space included.
CODE_PATH = re.compile(r"[^`\s]+")
# A bare path is ejryan89-skill-core's prose_paths PROSE_PATH, read whole, so a path never starts after a `%` or `\`.
BARE_PATH = re.compile(PROSE_PATH)
AGENT_DIRECTORIES = (".claude/agents/", ".github/agents/")


class MissingSkillError(RuntimeContractError):
    """The configured review skill is not in the commit it was to be read from."""


@dataclass
class Inspection:
    """What a review skill's own files say about how it runs."""

    skill: str
    commit: str
    tools: list[str] | None  # None: no tool list, so every tool (including delegation) is inherited
    delegates: str  # "yes" | "no" | "unknown"
    reason: str
    evidence: list[tuple[int, str]] = field(default_factory=list)
    references: list[str] = field(default_factory=list)


@dataclass
class ResolvedReviewer:
    manifest: dict[str, Any]
    source: str  # "repository-manifest" | "local-manifest" | "skill"
    location: str  # the manifest path (repository-relative or local) or the skill path
    local_root: Path | None = None
    inspection: Inspection | None = None


def _tool_grant(skill: str, text: str) -> tuple[list[str] | None, int]:
    """The tool list a skill's frontmatter grants, from `tools` (agents) or `allowed-tools` (skills), and the line
    number where its body starts. None is no list, a null one included, so every tool is inherited.

    A list written as text (`Read, Grep` or `Read Grep`) is split into entries by frontmatter.allowed_grants, keeping
    `Bash(git log:*)` whole.
    """
    try:
        found = frontmatter.split(frontmatter.document_lines(text))
        if found is None:
            return None, 1
        document = frontmatter.Frontmatter(found[0])
        value = document.value_unless_null("tools" if "tools" in document else "allowed-tools")
        grants = None if value is None else frontmatter.allowed_grants(value)
    except frontmatter.FrontmatterError as exc:
        raise RuntimeContractError(f"The review skill {skill} has frontmatter that cannot be read: {exc}") from exc
    return grants, found[1] + 1


def frontmatter_value(source: str, text: str, key: str) -> str | None:
    """A single value from a reviewer file's frontmatter, or None when the frontmatter or the key is absent, empty, or
    null.

    `source` names the file in the error raised when its frontmatter cannot be read.
    """
    try:
        return frontmatter.parse(text).string_unless_null(key) or None
    except frontmatter.FrontmatterError as exc:
        raise RuntimeContractError(f"{source} has frontmatter that cannot be read: {exc}") from exc


def _tool_name(spec: str) -> str:
    return spec.split("(", 1)[0].strip().casefold()


def _names_agent(stem: str, line: str, *, code: bool = False) -> bool:
    """Whether a line names the agent whose file stem this is.

    A plain word such as `review` is also ordinary prose, so it names the agent only in a code span, followed by
    "agent", or on a line that also delegates. Any other name (`db-review`, `SecReview`) is one wherever it appears.
    A `code` line is a code block's, whose backticks CommonMark reads as text, so it holds no span.
    """
    word = re.compile(rf"(?<![\w-]){re.escape(stem)}(?![\w-])")
    if not word.search(line):
        return False
    if not PLAIN_WORD.fullmatch(stem):
        return True
    return (
        (not code and any(word.search(span.text) for span in code_spans(line)))
        or any(AGENT_WORD.match(line, match.end()) for match in word.finditer(line))
        or bool(DELEGATION_TEXT.search(line) or DELEGATION_PHRASE.search(line))
    )


def _path_tokens(line: str, *, code: bool = False) -> list[tuple[int, int, str]]:
    """Each path a line names, as the column it starts at, the column past its end, and its text: a code span whose
    whole text is one, and a bare path outside such spans. A `code` line, a code block's, holds no span, so its paths
    are its bare ones."""
    found = [] if code else code_spans(line)
    spans = [(span.start, span.end, span.text) for span in found if CODE_PATH.fullmatch(span.text)]
    covered = Cover.of([(start, end) for start, end, _ in spans])
    bare = [
        (match.start(1), match.end(1), match.group(1))
        for match in BARE_PATH.finditer(line)
        if not covered.overlaps(match.start(1), match.end(1))
    ]
    return sorted(spans + bare)


def inspect_skill(skill: str, text: str, commit: str, repository_files: set[str]) -> Inspection:
    """Whether a review skill starts subagents, from its tool list and its text, with the evidence."""
    tools, body_start = _tool_grant(skill, text)
    names = {_tool_name(item) for item in tools} if tools is not None else None
    can_delegate = names is None or frontmatter.EVERY_TOOL in (tools or []) or bool(names & DELEGATION_TOOLS)
    own = PurePosixPath(skill)
    # Every file of a name: .claude/agents/ and .github/agents/ may both define it, and the skill needs each.
    agents: dict[str, list[str]] = {}
    for path in sorted(repository_files):
        if path.startswith(AGENT_DIRECTORIES) and path.endswith(".md") and PurePosixPath(path) != own:
            agents.setdefault(PurePosixPath(path).stem, []).append(path)
    evidence: list[tuple[int, str]] = []
    body = text_lines(text)[body_start - 1 :]
    # A link's destination as CommonMark reads it, outside code: percent-decoded, its escapes read, and `<…>` opened,
    # then resolved from the skill's folder; the link, its text and title included, is no bare path.
    destinations = link_destinations(body)
    linked = [link_target(skill, link.posix_path) for link in destinations if not link.is_url]
    references = {path for path in linked if path is not None and path in repository_files and path != skill}
    by_line: dict[int, list[Destination]] = {}
    for link in destinations:
        by_line.setdefault(link.line, []).append(link)
    taken = {line + body_start - 1: Cover.of(link_spans(body[line - 1], links)) for line, links in by_line.items()}
    nothing = Cover.of([])
    code = {index + body_start for index in code_block_lines(body)}
    for number, line in enumerate(body, start=body_start):
        named = [stem for stem in agents if _names_agent(stem, line, code=number in code)]
        if DELEGATION_TEXT.search(line) or named:
            evidence.append((number, flat_text(line)[:160]))
        for start, end, written in _path_tokens(line, code=number in code):
            if taken.get(number, nothing).overlaps(start, end):
                continue
            token = written.split("#", 1)[0].removeprefix("./")
            if token in repository_files and token != skill:
                references.add(token)
        references.update(path for stem in named for path in agents[stem])
    if not can_delegate:
        delegates, reason = "no", "its tool list grants neither Agent nor Task"
    elif evidence:
        delegates, reason = "yes", "it may start subagents and its text says it does"
    elif names is not None:
        delegates, reason = "unknown", "its tool list grants Agent or Task, but its text never says it starts one"
    else:
        delegates, reason = "no", "its text never mentions starting subagents"
    return Inspection(skill, commit, tools, delegates, reason, evidence if can_delegate else [], sorted(references))


def repository_files(checkout: Path, commit: str, runner: Runner = subprocess_runner) -> set[str]:
    """Every path in the commit's tree that is UTF-8.

    A path that is not can never be a reviewer file: the configuration, manifests, and skill text that name reviewer
    files are UTF-8, so nothing can name it. It is left out rather than failing the review over an unrelated file.
    """
    listing = _run_git(checkout, runner, "ls-tree", "-r", "--name-only", "-z", commit)
    return {name for name in listing.split("\0") if name and not has_undecodable(name)}


def inspect_configured_skill(checkout: Path, commit: str, skill: str, runner: Runner = subprocess_runner) -> Inspection:
    files = repository_files(checkout, commit, runner)
    if skill not in files:
        raise MissingSkillError(f"The configured review skill {skill} does not exist at {commit[:12]}")
    try:
        text = _read_git_file(checkout, commit, skill, runner).decode("utf-8-sig")
    except UnicodeError as exc:
        raise RuntimeContractError(f"The review skill {skill} is not UTF-8 text") from exc
    return inspect_skill(skill, text, commit, files)


def entrypoint_manifest(reviewer_id: str, inspection: Inspection) -> dict[str, Any]:
    """Run a review skill that starts no subagents as one entrypoint reviewer, carrying the files it names."""
    return validate_adapter_manifest(
        {
            "schema_version": 1,
            "id": reviewer_id,
            "protocol_version": ADAPTER_PROTOCOL_VERSION,
            "supports": ["initial", "re-review"],
            "required_capabilities": ["read-diff", "write-result"],
            "entrypoint": inspection.skill,
            "resources": inspection.references,
            "agent_profiles": [],
        }
    )


def manifest_location(reviewer: dict[str, Any], config_path: Path, repository: str) -> Path | None:
    """The local manifest a reviewer names: an absolute path, or `true` for the default beside the config."""
    if reviewer.get("manifest") is True:
        return default_manifest_path(config_path, repository)
    if isinstance(reviewer.get("manifest"), str):
        return Path(reviewer["manifest"])
    return None


def resolve_reviewer(
    reviewer: dict[str, Any],
    *,
    checkout: Path,
    commit: str,
    config_path: Path,
    repository: str,
    runner: Runner = subprocess_runner,
) -> ResolvedReviewer:
    """The manifest a repository reviewer runs with, from whichever of the three sources its config names.

    A skill that starts subagents is never run as an entrypoint: the nested subagents it starts would fail,
    so it needs a specialists manifest that routes its specialists directly.
    """
    if reviewer.get("manifest_path"):
        manifest = load_manifest_from_commit(checkout, commit, reviewer["manifest_path"], runner=runner)
        return ResolvedReviewer(manifest, "repository-manifest", reviewer["manifest_path"])
    inspection = inspect_configured_skill(checkout, commit, reviewer["skill"], runner)
    local = manifest_location(reviewer, config_path, repository)
    if local is not None:
        return ResolvedReviewer(load_manifest_from_file(local), "local-manifest", str(local), local.parent, inspection)
    if inspection.delegates == "yes":
        line = f" (line {inspection.evidence[0][0]}: {inspection.evidence[0][1]})" if inspection.evidence else ""
        raise RuntimeContractError(
            f"The review skill {inspection.skill} starts its own subagents{line}, which fails when it runs as a "
            "reviewer subagent. Give it a specialists manifest (reviewer.manifest); see inspect-reviewer."
        )
    return ResolvedReviewer(
        entrypoint_manifest(reviewer["id"], inspection), "skill", inspection.skill, inspection=inspection
    )
