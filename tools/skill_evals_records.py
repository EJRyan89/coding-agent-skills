"""Reading a skill evaluation run's record: its review, findings, and ledger, and the checks that make a record
count."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("review-insights")))

from review_insights import InsightError, load_report
from review_records import Finding, LedgerEntry, Review

# The reviewer subagent models a run is judged on, each by its name and the model ID a run sets and must find in its
# messages. The one place they are named. A run sets the ID, never Claude Code's alias of the same name, since an alias
# can resolve to another generation of the family, which would then be recorded under this name;
# tools/runtime_command_lines.py names each alias that resolves to another ID.
MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}
# The effort each model's reviewers run at, set beside the model in the home's reviewer agent and recorded with its
# results, so a row judges a stated effort rather than whatever effort Claude Code has saved for that model or gives
# a subagent on a model other than the session's. The one place they are named.
REVIEWER_EFFORT = {"haiku": "high", "sonnet": "high", "opus": "high"}
# The dated suffix a model's messages may carry after its ID.
DATED = re.compile(r"-[0-9]{8}")
# What a failure is, decided where the failure is made: a judgment the record shows, a run that recorded no review of
# its own, or a record that counts for nothing, since it is not the judged model's, no guard held its reviewers, or the
# session's output was cut, so whose it is cannot be told.
JUDGMENT, RUN, RECORD = "judgment", "run", "record"
# A record a run wrote, which its source has checked: a review record, which ejryan89-code-review-core's record contract
# holds, read through review, findings, and ledger_entries as that record's shapes, a review-insights report whose
# synthesis is recorded, read through synthesized, or a trigger record.
Record = Mapping[str, Any]
# The key a by-name document scenario's record carries the session's own tool calls under, read from its transcript,
# beside the review record's own keys, which judge only the review.
SESSION_CALLS = "session_calls"
# The key a session call carries, beside its tool's name and input, when its tool result reports an error.
FAILED_CALL = "failed"
# A synthesis run that recorded no synthesis of its own, as a NOT_COUNTED line and the results file say it.
NO_SYNTHESIS = "the run recorded no synthesis"


class RecordError(Exception):
    """A record that is missing, unreadable, refused, or lacks what an expectation reads. A record source's error
    says which kind of failure it is, RUN or RECORD; one an expectation's check raises is a JUDGMENT. A by-name run's
    error for a review it never recorded carries `calls`, the session's own tool calls, when its transcript shows
    the session's own choices, so an expectation read from those calls alone is still judged."""

    def __init__(self, message: str, kind: str = RUN, calls: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.calls = calls


@dataclass(frozen=True)
class RoutePin:
    """A route of a scenario's reviewer manifest that names its own model or effort. `model` is the model's name in
    MODELS, which the pipeline starts the route's reviewer on in place of the judged model, so a run judges that
    reviewer on it; None leaves the route on the judged model. `effort` is the manifest's effort, which the session
    starts the route's native subagent at through the Agent tool's `effort`, over the agent's, the judged model's
    REVIEWER_EFFORT; None leaves the route at REVIEWER_EFFORT."""

    route: str
    model: str | None = None
    effort: str | None = None


def route_model(pins: Sequence[RoutePin], route: str, model: str) -> str:
    """The model ID a route's reviewer runs on in a run judging `model`: its pinned model's, else the judged one's."""
    pinned = next((pin.model for pin in pins if pin.route == route and pin.model is not None), None)
    return MODELS[pinned or model]


def pinned_models(pins: Sequence[RoutePin]) -> list[str]:
    """The model IDs the routes pin, in MODELS order."""
    named = {pin.model for pin in pins}
    return [identifier for name, identifier in MODELS.items() if name in named]


# Which of a scenario's runs on a model: None when each runs once, or its number from 1 when it runs several times.
Index = int | None


def review(record: Record) -> Review:
    found: Review = record["review"]
    return found


def findings(record: Record) -> list[Finding]:
    found: list[Finding] = record["findings"]
    return found


def ledger_entries(record: Record) -> list[LedgerEntry]:
    ledger: list[LedgerEntry] | None = record.get("ledger")
    if ledger is None:
        raise RecordError("the record has no ledger")
    return ledger


def entry_severity(record: Record, key: tuple[int, str]) -> str:
    """The severity of the ledger entry with this version and ID."""
    entry = next((item for item in ledger_entries(record) if (item["version"], item["id"]) == key), None)
    if entry is None:
        raise RecordError(f"the record's ledger has no v{key[0]}:{key[1]}")
    return str(entry["severity"])


def judgments(record: Record) -> dict[tuple[int, str], str]:
    """This review's disposition of each ledger entry it judged, keyed by the entry's version and ID."""
    version = review(record)["version"]
    judged: dict[tuple[int, str], str] = {}
    for entry in ledger_entries(record):
        for item in entry["dispositions"]:
            if item.get("version") == version:
                judged[(entry["version"], entry["id"])] = str(item.get("disposition"))
    return judged


def session_calls(record: Record) -> list[dict[str, Any]]:
    """The session's own tool calls a by-name run's record carries, each its tool's name and input, in order. Raise
    RecordError for a record that carries none, which no by-name run's record is."""
    calls: list[dict[str, Any]] | None = record.get(SESSION_CALLS)
    if calls is None:
        raise RecordError("the record carries no tool calls of the session")
    return calls


def synthesized(record: Record) -> list[dict[str, Any]]:
    """The recommendations an insights report's recorded synthesis added, in the order it recorded them."""
    return [item for item in record["recommendations"] if item.get("kind") == "synthesized"]


def insights_report(path: Path, period: tuple[str, str], repository: str) -> Record:
    """The insights report at `path`, read and validated by review-insights' own reader, when it covers the period and
    the one repository the scenario names and its synthesis is recorded. Raise RecordError, a RUN failure, when it
    cannot be read, covers another range or other repositories, or its synthesis is still pending, skipped, or absent:
    the run recorded no synthesis of the scenario's own, so there is nothing of the model to judge."""
    try:
        report = load_report(path)
    except (OSError, InsightError) as exc:
        raise RecordError(f"{NO_SYNTHESIS}: {exc}") from exc
    covered = (report["start_date"], report["end_date"], report["repositories"])
    if covered != (*period, [repository]):
        found = f"{covered[0]} to {covered[1]} of {', '.join(covered[2]) or 'no repository'}"
        raise RecordError(f"{NO_SYNTHESIS} of {period[0]} to {period[1]} of {repository}: its report covers {found}")
    synthesis = report.get("synthesis")
    status = synthesis.get("status") if isinstance(synthesis, dict) else None
    if status != "complete":
        raise RecordError(f"{NO_SYNTHESIS}: its synthesis is {status or 'absent'}, not complete")
    return report


def record_name(model: str, index: Index) -> str:
    """A record's file name under --records: the model's, and with several runs, the run's number after it."""
    return f"{model}.json" if index is None else f"{model}-{index}.json"


def transcript_name(model: str, index: Index) -> str:
    """The file name under --records of a by-name run's session transcript, beside its record's."""
    return f"{record_name(model, index).removesuffix('.json')}.jsonl"


def names_model(name: str, model_id: str) -> bool:
    """Whether a message's model is that model ID, with or without a dated suffix."""
    return name == model_id or (name.startswith(model_id) and DATED.fullmatch(name[len(model_id) :]) is not None)


def unguarded(record: Record) -> str | None:
    """Why the record shows a reviewer the reviewer guard did not hold, or whose reads of its diff it did not count,
    or None. The guard's claim starts the role's read log, so a held reviewer's files_read is a count, if only 0; null
    means no guard ran. Its PostToolUse hook counts each Read of the role's diff, so a held reviewer's diff_read is a
    count too, if of no line; null, or none at all, means no hook counted it."""
    reviewers = review(record).get("reviewers")
    if not reviewers:
        return "the record names no reviewer"
    loose = [str(reviewer["id"]) for reviewer in reviewers if reviewer.get("files_read") is None]
    if loose:
        return f"no reviewer guard held {', '.join(loose)}: its files_read is null"
    uncounted = [str(reviewer["id"]) for reviewer in reviewers if reviewer.get("diff_read") is None]
    return (
        f"no reviewer guard counted the diff reads of {', '.join(uncounted)}: its diff_read is null"
        if uncounted
        else None
    )


def unreported_model(record: Record, model: str, pins: Sequence[RoutePin] = ()) -> str | None:
    """Why the record does not show every reviewer on the model ID it runs on, by the model each reviewer's result
    reports, or None: a route the manifest pins on its pinned model's, and every other on the judged model's. A
    reviewer reports its own model, so this is weaker than a run's check of the transcript."""
    others = [
        f"{reviewer['id']} on {reviewer.get('model', 'no model it reports')}"
        for reviewer in review(record).get("reviewers", [])
        if not names_model(str(reviewer.get("model", "")), route_model(pins, str(reviewer["id"]), model))
    ]
    if not others:
        return None
    pinned = " or the model its route pins" if any(pin.model for pin in pins) else ""
    return f"its reviewers did not all run on {MODELS[model]}{pinned}: {', '.join(others)}"
