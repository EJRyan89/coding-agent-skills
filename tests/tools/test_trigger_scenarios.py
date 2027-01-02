"""The committed trigger scenarios tools/skill_evals.py runs, held to the shipped skills' descriptions they draw on:
each loads and judges a stub record, and the ones written from a description ask what it names. No model is called.

It reads the SKILL.md files job_selection's CHANGE_REACHES adds it for, apart from tests/tools/test_skill_evals.py, one
of the longest suites, so a change to a description does not run that suite."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import frontmatter

from tools import skill_evals_judging, skill_evals_records, skill_evals_scenarios


def description_of(skill: str) -> str:
    return (
        frontmatter.read(skill_evals_scenarios.REPOSITORY_ROOT / "skills" / skill / "SKILL.md").string("description")
        or ""
    )


def test_the_worked_trigger_scenario_draws_on_its_description_and_a_neighbour_s() -> None:
    scenario = skill_evals_scenarios.load_scenarios("audit-skill")[0]
    assert (scenario.name, scenario.mode) == ("description", skill_evals_scenarios.TRIGGER)
    # The requests ask what the description's "Use it when" sentence names, and the near misses what the neighbour's.
    assert (
        "Use it when asked what a skill costs to run, why it is slow or expensive, whether its allowed-tools grants "
        "are too broad, whether its SKILL.md names the lines its scripts print, or to audit or check it before "
        "shipping, and start it before finding or reading the skill's files yourself; not to edit a skill or say what "
        "it does." in description_of("audit-skill")
    )
    assert "Use it when asked to audit or check a repository's agent instructions or setup" in description_of(
        "audit-ai-config"
    )
    assert len(scenario.requests) == 5
    assert all("skill" in request for request in scenario.requests), scenario.requests
    spec = json.loads((scenario.directory / "scenario.json").read_text(encoding="utf-8"))
    neighbours, unserved = spec["near_misses"], spec["unserved"]
    assert all("repository" in request for request in neighbours), neighbours
    assert scenario.near_misses == (*neighbours, *unserved)
    # Requests no skill serves, which name a skill as the requests do, so only the description tells them apart.
    assert unserved == [
        "Fix the typo in the dotnet-format skill's description.",
        "What does the review-insights skill do?",
    ]


# Every committed trigger scenario's folder: validation holds that each skill the model may start has one.
COMMITTED_TRIGGERS = sorted(
    path.parent
    for path in skill_evals_scenarios.SCENARIO_ROOT.glob("*/*/scenario.json")
    if json.loads(path.read_text(encoding="utf-8")).get("mode") == skill_evals_scenarios.TRIGGER
)


@pytest.mark.parametrize("folder", COMMITTED_TRIGGERS, ids=lambda folder: f"{folder.parent.name}/{folder.name}")
def test_every_committed_trigger_scenario_loads_and_judges_a_stub_record_each_way(folder: Path) -> None:
    skill = folder.parent.name
    scenario = skill_evals_scenarios.load_scenario(skill, folder)
    # A trigger scenario names no document, so it is no by-name one, run one at a time and judged on its transcript.
    assert not scenario.by_name
    # A request that leaves the skill's name out is started by the description alone.
    assert any(skill not in request for request in scenario.requests), scenario.requests

    def record(requested: list[str], missed: list[str]) -> dict[str, Any]:
        sessions = [{"request": item, "started": requested} for item in scenario.requests]
        sessions += [{"request": item, "started": missed} for item in scenario.near_misses]
        return {"requests": sessions, "models": ["claude-haiku-5-5"]}

    expected = len(scenario.requests) + len(scenario.near_misses)
    ideal = skill_evals_judging.judge([scenario], ["haiku"], lambda *_: record([skill, "other"], ["other"]))
    assert [outcome.failure for outcome in ideal] == [None] * expected
    inverted = skill_evals_judging.judge([scenario], ["haiku"], lambda *_: record([], [skill]))
    assert [outcome.kind for outcome in inverted] == [skill_evals_records.JUDGMENT] * expected


# Each form review-prs' description says a pull request is named in, as a request writes it.
PULL_REQUEST_FORMS = {
    "number": re.compile(r"\bpull request [0-9]+\b"),
    "owner/repo#number": re.compile(r"(?<![\w./-])[\w.-]+/[\w.-]+#[0-9]+\b"),
    "URL": re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/[0-9]+\b"),
}


def test_the_review_prs_trigger_scenario_names_a_pull_request_in_every_form_its_description_does() -> None:
    assert "named by number, owner/repo#number, or URL" in description_of("review-prs")
    (scenario,) = skill_evals_scenarios.load_scenarios("review-prs", ["description"])
    asked = {name for name, form in PULL_REQUEST_FORMS.items() if any(map(form.search, scenario.requests))}
    assert asked == set(PULL_REQUEST_FORMS)
