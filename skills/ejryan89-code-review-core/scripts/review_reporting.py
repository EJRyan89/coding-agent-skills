"""What finalize and prepare report: reviewer summaries, canary stats, and ready runs."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from flat_text import single_line
from review_records import DiffRead, Review, source_parts
from review_run import ReadCount
from review_runtime import SUBAGENT_SETTINGS


def reviewer_summaries(
    roles: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    attempts: dict[str, int],
    *,
    single: bool,
    seconds: dict[str, int] | None = None,
    models: dict[str, str] | None = None,
    efforts: dict[str, str] | None = None,
    own_summaries: dict[str, str] | None = None,
    reads: dict[str, ReadCount] | None = None,
    diffs: Mapping[str, DiffRead | None] | None = None,
) -> list[dict[str, Any]]:
    """Which reviewers ran, the files each covered, the findings it raised, how often it was rerun, its time, the
    effort it was started at where `efforts` names one, the snapshot files it read and its searches of the snapshot,
    with `diffs`, what it read of its diff, and with `own_summaries`, its own summary.

    A finding merged from several specialists counts for each of them. With `reads`, a reviewer it does not count, as
    no guard held it, reads null for every count: unknown, not zero; so does its `diff_read` with `diffs`.
    """
    summaries = []
    for role in roles:
        raised = (
            len(findings) if single else sum(1 for finding in findings if role["id"] in source_parts(finding["source"]))
        )
        summaries.append(
            {
                "id": role["id"],
                "category": role["category"],
                "files": len(role["files"]),
                "findings": raised,
                "retries": attempts.get(role["id"], 0),
                "dispositions_only": role["dispositions_only"],
            }
        )
        if seconds and role["id"] in seconds:
            summaries[-1]["seconds"] = seconds[role["id"]]
        if models and role["id"] in models:
            summaries[-1]["model"] = models[role["id"]]
        if efforts and role["id"] in efforts:
            summaries[-1]["effort"] = efforts[role["id"]]
        if own_summaries and role["id"] in own_summaries:
            summaries[-1]["summary"] = own_summaries[role["id"]]
        if reads is not None:
            counted = reads.get(role["id"])
            summaries[-1]["files_read"] = None if counted is None else counted["files"]
            summaries[-1]["bytes_read"] = None if counted is None else counted["bytes"]
            summaries[-1]["searches"] = None if counted is None else counted["searches"]
        if diffs is not None:
            summaries[-1]["diff_read"] = diffs.get(role["id"])
    return summaries


def _count_or_unknown(value: int | None) -> str:
    return "unknown" if value is None else str(value)


def stats_lines(review: Review) -> list[str]:
    """A canary's snapshot and read counts, as finalize prints them after `STATS <selector> `: the numbers its record
    holds, and none for a field the record leaves out, as a record written before searches were counted leaves out
    `searches`."""
    lines = []
    snapshot = review.get("snapshot")
    if snapshot is not None:
        seconds = " ".join(f"{phase}={value:.1f}s" for phase, value in snapshot["seconds"].items())
        # Absent from records written before exclusions were counted.
        excluded = (
            ""
            if "excluded" not in snapshot
            else " excluded="
            + (",".join(f"{reason}:{count}" for reason, count in snapshot["excluded"].items()) or "none")
        )
        lines.append(
            f"snapshot source={snapshot['source']} files={snapshot['files']} bytes={snapshot['bytes']}{excluded} "
            f"{seconds}"
        )
    lines.extend(
        f"reviewer {reviewer['id']} files_read={_count_or_unknown(reviewer['files_read'])} "
        f"bytes_read={_count_or_unknown(reviewer['bytes_read'])}"
        + (f" searches={_count_or_unknown(reviewer['searches'])}" if "searches" in reviewer else "")
        for reviewer in review.get("reviewers", [])
        if "files_read" in reviewer
    )
    return lines


def _print_ready(result: dict[str, Any]) -> None:
    print(single_line(f"RUN {result['selector']} {result['run']}"))
    for note in result["notes"]:
        print(single_line(f"NOTE {result['selector']} {note}"))
    if result["dispatch"] == "copilot-host":
        print(single_line(f"HOST copilot-cli {result['run']}"))
        return
    if result["dispatch"] == "inline":
        print(single_line(f"INLINE {result['run']}"))
        return
    for role in result["roles"]:
        print(single_line(f"ROLE {role['id']} {role['prompt_file']}"))
        _print_settings(result["selector"], role, result["runtime"])


def _print_settings(selector: str, role: dict[str, Any], runtime: str) -> None:
    """The model a role's trusted profile asks for, and on a runtime whose native delegation takes one, the effort the
    run recorded for it; the orchestrator starts that role's subagent with them."""
    if role.get("model"):
        print(single_line(f"MODEL {selector} {role['id']} {role['model']}"))
    if role.get("effort") and "effort" in SUBAGENT_SETTINGS[runtime]:
        print(single_line(f"EFFORT {selector} {role['id']} {role['effort']}"))
