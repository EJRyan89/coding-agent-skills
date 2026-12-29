"""Judging every run of every scenario against its expectations, and the lines that report it."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import file_presence
import json_reader
from name_lists import listed_names
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

from review_records import validate_record

from tools import claude_stream
from tools.skill_evals_records import (
    JUDGMENT,
    MODELS,
    RECORD,
    RUN,
    SESSION_CALLS,
    Index,
    Record,
    RecordError,
    insights_report,
    names_model,
    record_name,
    transcript_name,
    unguarded,
    unreported_model,
)
from tools.skill_evals_runs import (
    RECORD_VERSION,
    RecordSource,
    run_token,
    scenario_indexes,
    session_tool_calls,
    synthesis_scope,
    unrecorded_calls,
)
from tools.skill_evals_scenarios import SYNTHESIS, TRIGGER, Scenario, quote


@dataclass(frozen=True)
class Outcome:
    scenario: str
    model: str
    label: str
    failure: str | None
    # JUDGMENT, RUN, or RECORD for a failure; None when the expectation passed.
    kind: str | None = None
    run: Index = None
    # Whether it was judged on the session's own tool calls alone, from a by-name run that recorded no review.
    from_transcript: bool = False
    # Whether a judgment that failed found its finding, rated below the severity the expectation asks.
    below_severity: bool = False


def trigger_record_problem(record: object, scenario: Scenario, model: str) -> str | None:
    """Why a trigger record is not one of this scenario on this model, or None: an object of the session of each of
    the scenario's requests, once each, with the skills it started, and the model IDs the sessions ran on, every one
    the model's."""
    if not isinstance(record, dict) or set(record) != {"requests", "models"}:
        return "it is not a trigger record, an object of requests and models"
    entries, models = record["requests"], record["models"]
    if not isinstance(entries, list) or any(
        not isinstance(entry, dict)
        or set(entry) != {"request", "started"}
        or not isinstance(entry["request"], str)
        or not isinstance(entry["started"], list)
        or any(not isinstance(name, str) for name in entry["started"])
        for entry in entries
    ):
        return "each of its requests must be an object of the request and the skills its session started"
    if sorted(entry["request"] for entry in entries) != sorted([*scenario.requests, *scenario.near_misses]):
        return "its requests are not the scenario's, each once"
    if not isinstance(models, list) or not models or any(not isinstance(name, str) for name in models):
        return "its models must be the model IDs its sessions ran on"
    other = sorted(name for name in models if not names_model(name, MODELS[model]))
    return f"its sessions ran on {listed_names(other, line=str)}, not {MODELS[model]}" if other else None


def records_in(directory: Path) -> RecordSource:
    """A record source reading DIR/<scenario>/<model>.json, or DIR/<scenario>/<model>-<run>.json for each of several
    runs, holding each record to what a run's is held to: for a trigger scenario, trigger_record_problem; for a
    synthesis scenario, review-insights' report reader, covering the scenario's range and repository, and a recorded
    synthesis; for any other, the record contract,
    the scenario's review version, a guard that held every reviewer, and each reviewer's reported model, the one its
    route pins or else the judged one. A synthesis record is the insights report, which names neither the model nor
    the guard, so neither is checked here. A by-name run's missing or unreadable record carries the session's own
    tool calls from the transcript beside it when unrecorded_error finds them, as a run's does."""

    def source(scenario: Scenario, model: str, index: Index) -> Record:
        path = directory / scenario.name / record_name(model, index)
        transcript = directory / scenario.name / transcript_name(model, index)
        if scenario.mode == SYNTHESIS:
            try:
                present = file_presence.is_present(path)
            except OSError as exc:
                raise RecordError(f"cannot read {path}: {exc}") from exc
            if not present:
                raise RecordError(f"no record at {path}")
            return insights_report(path, *synthesis_scope(scenario))
        try:
            record: Record = json_reader.read_file(path)
        except FileNotFoundError as exc:
            raise unrecorded_error(scenario, transcript, f"no record at {path}") from exc
        except (OSError, ValueError) as exc:
            raise unrecorded_error(scenario, transcript, f"cannot read {path}: {exc}") from exc
        if scenario.mode == TRIGGER:
            problem = trigger_record_problem(record, scenario, model)
            if problem:
                raise RecordError(f"{path} counts for nothing: {problem}", RECORD)
            return record
        try:
            validate_record(record)
        except ValueError as exc:
            raise RecordError(f"{path} is not a review record: {exc}", RECORD) from exc
        version, wanted = record["review"]["version"], RECORD_VERSION[scenario.mode]
        reason = (
            f"it is review version {version}, not the {wanted} a {scenario.mode} run records"
            if version != wanted
            else unguarded(record) or unreported_model(record, model, scenario.pins)
        )
        if reason:
            raise RecordError(f"{path} counts for nothing: {reason}", RECORD)
        if scenario.by_name:
            return {**record, SESSION_CALLS: transcript_calls(transcript)}
        return record

    return source


def unrecorded_error(scenario: Scenario, path: Path, reason: str) -> RecordError:
    """The RUN failure, for `reason`, of a run under --records whose record is missing or unreadable. A by-name run's
    carries the session's own tool calls in the transcript at `path` when unrecorded_calls finds them, and adds why
    the transcript cannot be read when it exists and cannot be; a missing transcript, one in a shape the reader does
    not read, or one of a run that does not count leaves the reason to stand for every expectation."""
    if not scenario.by_name:
        return RecordError(reason)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return RecordError(reason)
    except (OSError, UnicodeDecodeError) as exc:
        return RecordError(f"{reason}; cannot read {path}: {exc}")
    try:
        calls = unrecorded_calls(text, scenario)
    except claude_stream.StreamError:
        calls = None
    return RecordError(reason, calls=calls)


def transcript_calls(path: Path) -> list[dict[str, Any]]:
    """The session's own tool calls in a by-name run's transcript under --records. Raise RecordError, a RUN failure,
    when it cannot be read, and a RECORD failure when its stream holds what the reader does not read."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise RecordError(f"no transcript at {path}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise RecordError(f"cannot read {path}: {exc}") from exc
    try:
        return session_tool_calls(text)
    except claude_stream.StreamError as exc:
        raise RecordError(f"{path} counts for nothing: {exc}", RECORD) from exc


def counts(outcomes: Sequence[Outcome], varies: bool) -> str:
    """The expectations passed of those checked, and over several runs, the runs that passed every expectation of
    theirs, of the runs judged: `3/3 (1/1 runs)` reads as every run passing, the pass^k of k runs. A run whose only
    outcomes are passes judged on the session's calls alone is no run judged, since it measured nothing of the
    reviewers; one whose such judgment failed is a run that failed. Several runs none of which is judged read
    `(0/0 runs)`, so the cell still says the scenario ran several times. A scenario known to vary says so after its
    runs, as `2/3 (2/3 runs; varies)`, so a fail is read against its usual spread. The expectations whose finding was
    caught below its severity, which are among the failed ones, are counted last, as `1/2 (1 below severity)`, and one
    with none says nothing of them. No separator is a comma, which splits a By scenario cell."""
    passed = f"{sum(1 for outcome in outcomes if outcome.failure is None)}/{len(outcomes)}"
    numbered = {
        outcome.run
        for outcome in outcomes
        if outcome.run is not None and not (outcome.from_transcript and outcome.failure is None)
    }
    notes = []
    if any(outcome.run is not None for outcome in outcomes):
        failed = {outcome.run for outcome in outcomes if outcome.failure is not None}
        notes += [f"{len(numbered - failed)}/{len(numbered)} runs", *(["varies"] if varies else [])]
    if below := sum(1 for outcome in outcomes if outcome.below_severity):
        notes.append(f"{below} below severity")
    return f"{passed} ({'; '.join(notes)})" if notes else passed


def judge(scenarios: Sequence[Scenario], models: Sequence[str], source: RecordSource, runs: int = 1) -> list[Outcome]:
    """Every expectation of every run of every scenario on every model, each scenario run `runs` times, or
    VARYING_RUNS at least when it is known to vary. A record the source could not give fails each
    of its expectations with the source's reason and kind, but one read from the session's own tool calls alone,
    which is judged on them when the source's error carries them; an expectation the record fails is a judgment."""
    outcomes = []
    for scenario in scenarios:
        for model in models:
            for index in scenario_indexes(scenario, runs):
                try:
                    record: Record | None = source(scenario, model, index)
                    missing, kind, calls = None, None, None
                except RecordError as exc:
                    record, missing, kind, calls = None, str(exc), exc.kind, exc.calls
                for item in scenario.expectations:
                    alone = record is None and calls is not None and item.from_transcript
                    judged = {SESSION_CALLS: calls} if alone else record
                    failure, reason, below = missing, kind, False
                    if judged is not None:
                        try:
                            failure, below = item.check(judged), item.below_severity(judged)
                        except RecordError as exc:
                            failure = str(exc)
                        reason = None if failure is None else JUDGMENT
                    outcomes.append(Outcome(scenario.name, model, item.label, failure, reason, index, alone, below))
    return outcomes


def outcome_line(skill: str, outcome: Outcome) -> str:
    fact = f"{skill} {outcome.scenario} {outcome.model}{run_token(outcome.run)} {outcome.label}"
    return f"PASS {fact}" if outcome.failure is None else f"FAIL {fact} {outcome.kind} {quote(outcome.failure)}"


def not_counted_line(scenario: str, model: str, kind: str, reason: str, index: Index = None) -> str:
    return f"NOT_COUNTED {scenario} {model}{run_token(index)} {kind} {quote(reason)}"


def not_counted(outcomes: Sequence[Outcome]) -> list[str]:
    """One line per run of a scenario on a model whose record counts for nothing, with the reason each of its
    expectations failed with, in the order judged."""
    lines = {
        (outcome.scenario, outcome.model, outcome.run): not_counted_line(
            outcome.scenario, outcome.model, outcome.kind, failure, outcome.run
        )
        for outcome in outcomes
        if (failure := outcome.failure) is not None and outcome.kind in (RUN, RECORD)
    }
    return list(lines.values())


def runs_lines(outcomes: Sequence[Outcome]) -> list[str]:
    """Over several runs, one line per scenario and model, in the order judged: the runs that passed every
    expectation of theirs, of the runs, and whether that is all of them, some, or none."""
    passed: dict[tuple[str, str], dict[Index, bool]] = {}
    for outcome in outcomes:
        if outcome.run is not None:
            mine = passed.setdefault((outcome.scenario, outcome.model), {})
            mine[outcome.run] = mine.get(outcome.run, True) and outcome.failure is None
    lines = []
    for (scenario, model), by_run in passed.items():
        count = sum(by_run.values())
        every = "all" if count == len(by_run) else "none" if count == 0 else "some"
        lines.append(f"RUNS {scenario} {model} {count}/{len(by_run)} {every}")
    return lines


def table(scenarios: Sequence[Scenario], models: Sequence[str], outcomes: Sequence[Outcome]) -> list[str]:
    """A Markdown table: one row per scenario, one column per model, each cell its counts."""
    lines = [f"| Scenario | {' | '.join(models)} |", f"| --- |{' --- |' * len(models)}"]
    for scenario in scenarios:
        cells = [
            counts(
                [outcome for outcome in outcomes if outcome.scenario == scenario.name and outcome.model == model],
                scenario.varies,
            )
            for model in models
        ]
        lines.append(f"| {scenario.name} | {' | '.join(cells)} |")
    return lines


def report(skill: str, outcomes: Sequence[Outcome]) -> bool:
    """Print each record that counts for nothing, then every outcome, then over several runs each scenario's runs
    passed on each model; return whether any expectation failed."""
    for line in [
        *not_counted(outcomes),
        *(outcome_line(skill, outcome) for outcome in outcomes),
        *runs_lines(outcomes),
    ]:
        print(line)
    return any(outcome.failure is not None for outcome in outcomes)
