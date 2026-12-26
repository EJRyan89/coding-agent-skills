"""An audit-skill report's findings as a reviewer result, the format ejryan89-code-review-core validates.

`read_report` reads the report SKILL.md's template renders. Each of the four bucket sections, `## Token footprint`,
`## Tool-call efficiency`, `## Agent delegation cost`, and `## Model, tools & listing`, appears exactly once. Under it,
a `### MUST FIX` or `### SUGGESTIONS` heading starts a severity, and every other non-blank line of the section is either
a finding bullet under one of them, `- [<file>:<line>] <description> — <recommendation>`, or, for a bucket with no
finding, `No issues found. ✓` before any severity heading. `<file>` is a path relative to the skill folder, in forward
slashes, that stays inside it. Anything else in a bucket section is refused, naming its line, so no finding is dropped:
a bullet of another shape, text between findings, or a heading other than a severity. Outside the bucket sections, a
severity heading is refused wherever it stands, and a line of a finding's form is refused until the last bucket section
has been met, since either would hold a finding no bucket reads. A heading is read as ejryan89-skill-core's
`markdown_sections` reads one, so a heading-shaped line in a code block is the block's text, which the section then
refuses. The report's other sections, its Scope, verdict, and top wins, are not otherwise read; the top wins, after
the buckets, may restate a finding in its form.

`reviewer_result` builds the result from those findings, and `validate` checks it with the core's own
`validate_adapter_result`, so the file is held to the rule a reviewer's result is.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import whole_number
from flat_text import flat_text
from markdown_sections import THEMATIC_BREAK, document_headings, is_blank, list_item
from review_config import SKILL_AUDIT_PULL_NUMBER as AUDIT_PULL_NUMBER
from review_config import SKILL_AUDIT_REPOSITORY as AUDIT_REPOSITORY
from review_config import safe_repository_path
from review_records import ADAPTER_PROTOCOL_VERSION, RecordError, validate_adapter_result
from text_lines import text_lines

# Each bucket's heading as the report renders it, and the category its findings carry in the reviewer result.
BUCKETS = {
    "Token footprint": "token-footprint",
    "Tool-call efficiency": "tool-call-efficiency",
    "Agent delegation cost": "agent-delegation-cost",
    "Model, tools & listing": "model-tools-listing",
}
# Each severity heading of a bucket, and the reviewer result's severity it stands for.
SEVERITY_HEADINGS = {"MUST FIX": "MUST_FIX", "SUGGESTIONS": "SUGGESTION"}
# What a bucket with no finding holds in place of its severity headings.
NO_ISSUES = "No issues found. ✓"
# A finding bullet's text: its anchor, then its description and recommendation, which SEPARATOR divides.
ANCHORED = re.compile(r"\[(?P<file>[^\]\n]+):(?P<line>[^\]\n:]+)\][ \t]++(?P<text>.*\S)[ \t]*")
SEPARATOR = " — "
FINDING_FORM = "- [<file>:<line>] <description> — <recommendation>"
# The placeholders AUDIT_REPOSITORY and AUDIT_PULL_NUMBER, imported from the core: the audit measures a commit, not a
# pull request, and the reviewer result format requires one. The repository is under the core's LOCAL_OWNER, which
# names nobody's repository, and the number is the first a pull request can have. The core's review_post.py checks
# head_sha against the pull request's head and takes the pull request's real repository and number from its own
# arguments; neither value here names one.
# The reviewer each result names, and the source each finding names.
REVIEWER = "audit-skill"


class ReportError(ValueError):
    """A report whose findings cannot all be read; the message names the line."""


@dataclass(frozen=True)
class ReportFinding:
    """One finding bullet: its bucket's heading, its severity as the reviewer result spells it, the file relative to
    the skill folder and the line it anchors on, its description and recommendation, and its own line in the report."""

    bucket: str
    severity: str
    file: str
    line: int
    description: str
    recommendation: str
    report_line: int


def read_report(text: str) -> list[ReportFinding]:
    """Every finding of the report `text`, in report order, or ReportError naming the first line it cannot read or the
    bucket section it lacks or repeats."""
    lines = text_lines(text)
    headings = dict(document_headings(lines))
    findings: list[ReportFinding] = []
    seen: set[str] = set()
    bucket: str | None = None
    severity: str | None = None
    # The bucket a thematic break ended, until the next heading: nothing but blank lines may stand between them.
    closed: str | None = None
    for index, line in enumerate(lines):
        number = index + 1
        heading = headings.get(index)
        if heading is not None:
            bucket, severity = _heading(heading, bucket, number, seen)
            closed = None
        elif is_blank(line):
            continue
        elif bucket is None and closed is None:
            if len(seen) < len(BUCKETS) and _parsed(line) is not None:
                raise ReportError(f"report line {number} is a finding outside the four bucket sections: {_shown(line)}")
        elif closed is not None:
            raise ReportError(
                f"report line {number} follows the --- that ends ## {closed}, before the next heading: {_shown(line)}"
            )
        elif bucket is not None and THEMATIC_BREAK.fullmatch(line):
            closed, bucket, severity = bucket, None, None
        elif bucket is not None and not (severity is None and line.strip() == NO_ISSUES):
            findings.append(_finding(line, bucket, severity, number))
    missing = [name for name in BUCKETS if name not in seen]
    if missing:
        raise ReportError(f"the report has no {', '.join(f'## {name}' for name in missing)} section")
    return findings


def _heading(heading: re.Match[str], bucket: str | None, number: int, seen: set[str]) -> tuple[str | None, str | None]:
    """The bucket and severity a heading at report line `number` starts, given the bucket it lies in; `seen` gathers
    the buckets met so far."""
    level, text = len(heading.group("marks")), heading.group("text").strip()
    if text in SEVERITY_HEADINGS and (bucket is None or level != 3):
        raise ReportError(
            f"report line {number} is a severity heading that is not a ### heading of a bucket section: "
            f"{flat_text(heading.group(0)).strip()}"
        )
    if level <= 2:
        if level == 2 and text in BUCKETS:
            if text in seen:
                raise ReportError(f"report line {number} repeats the ## {text} section")
            seen.add(text)
            return text, None
        return None, None
    if bucket is None:
        return None, None
    if level == 3 and text in SEVERITY_HEADINGS:
        return bucket, SEVERITY_HEADINGS[text]
    raise ReportError(
        f"report line {number} is a heading under ## {bucket} that is neither ### MUST FIX nor ### SUGGESTIONS: "
        f"{flat_text(heading.group(0)).strip()}"
    )


def _finding(line: str, bucket: str, severity: str | None, number: int) -> ReportFinding:
    """The finding a non-blank line of bucket section `bucket` holds at report line `number`, under `severity`."""
    shown = _shown(line)
    if severity is None:
        raise ReportError(
            f"report line {number} under ## {bucket} lies outside a ### MUST FIX or ### SUGGESTIONS heading: {shown}"
        )
    parsed = _parsed(line)
    if parsed is None:
        raise ReportError(f"report line {number} is not a finding of the form {FINDING_FORM}: {shown}")
    file, anchor, description, recommendation = parsed
    if not anchor or not safe_repository_path(file) or any(part in ("", ".") for part in file.split("/")):
        raise ReportError(
            f"report line {number} anchors on {file}:{anchor}, not a line of a file inside the skill folder: {shown}"
        )
    return ReportFinding(bucket, severity, file, anchor, description, recommendation, number)


def _parsed(line: str) -> tuple[str, int, str, str] | None:
    """The file, line, description, and recommendation of a line of a finding's form, `FINDING_FORM`, whatever its
    anchor names, or None for a line of another form."""
    item = list_item(line)
    anchored = None if item is None else ANCHORED.fullmatch(item)
    if anchored is None:
        return None
    description, _, recommendation = anchored.group("text").partition(SEPARATOR)
    anchor = whole_number.parse(anchored.group("line"))
    if anchor is None or not description.strip() or not recommendation.strip():
        return None
    return anchored.group("file"), anchor, description.strip(), recommendation.strip()


def _shown(line: str) -> str:
    """A report line as a refusal names it, on one line."""
    return flat_text(line).strip()


def reviewer_result(
    findings: list[ReportFinding], anchored: list[str], prefix: str, commit: str, skill: str
) -> dict[str, Any]:
    """The reviewer result of `findings`, each with the text of the line it anchors on from `anchored`, at their paths
    in the repository, which `prefix` (the skill folder's, ending in `/`, or empty at the repository's top) starts,
    measured at `commit`. A finding's evidence is that line, named by its path and number."""
    must = sum(finding.severity == "MUST_FIX" for finding in findings)
    verdict = "FIX BEFORE SHIPPING" if must else "READY TO SHIP"
    return {
        "protocol_version": ADAPTER_PROTOCOL_VERSION,
        "repository": AUDIT_REPOSITORY,
        "pull_number": AUDIT_PULL_NUMBER,
        "head_sha": commit,
        "summary": f"{REVIEWER} {skill}: {verdict}, {must} MUST FIX and {len(findings) - must} SUGGESTIONS",
        "reviewer": REVIEWER,
        "status": "complete",
        "findings": [
            {
                "candidate_key": f"A{position:03d}",
                "severity": finding.severity,
                "category": BUCKETS[finding.bucket],
                "path": f"{prefix}{finding.file}",
                "line": finding.line,
                "body": f"{finding.description}\n\nRecommendation: {finding.recommendation}",
                "evidence": f"{prefix}{finding.file}:{finding.line}: {text or '(blank line)'}",
                "source": REVIEWER,
            }
            for position, (finding, text) in enumerate(zip(findings, anchored, strict=True), start=1)
        ],
    }


def validate(result: dict[str, Any], commit: str) -> None:
    """The core's validation of a reviewer result, against the placeholder request and `commit`; ReportError naming
    the core's reason when it refuses the result."""
    try:
        validate_adapter_result(
            result,
            expected_repository=AUDIT_REPOSITORY,
            expected_number=AUDIT_PULL_NUMBER,
            expected_head_sha=commit,
        )
    except RecordError as error:
        raise ReportError(f"the findings are not a valid reviewer result: {error}") from error
