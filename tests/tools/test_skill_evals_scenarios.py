"""tools/skill_evals_scenarios.py: a name holding the separator reads as one name in each line that lists names."""

from __future__ import annotations

import datetime
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import evaluation_results

from tools import skill_evals_judging, skill_evals_results, skill_evals_runs
from tools import skill_evals_scenarios as scenarios

# A changed file whose path holds the separator, beside one whose path does not.
SPLIT, PLAIN = "docs/a, b.md", "c.md"
LISTED = '"docs/a, b.md", c.md'
REACH = {"docs-review": [SPLIT, PLAIN]}
DELETED: dict[str, dict[str, Any]] = {"src/a, b.py": {"added": {}}, "c.py": {"added": {}}}
DELETED_LISTED = '"src/a, b.py", c.py'


@pytest.mark.parametrize(
    ("refuse", "listed"),
    [
        (lambda: scenarios._adds(DELETED), f"({DELETED_LISTED})"),
        (
            lambda: scenarios._anchored(["docs-review"], {"docs-review": list(DELETED)}, DELETED),
            f"its route reaches only {DELETED_LISTED}, which",
        ),
        (lambda: scenarios._unrun(["docs-review"], REACH, None), f"its route reaches {LISTED}, so"),
        (lambda: scenarios._reached([("docs-review", ("other.md",))], REACH), f"its route reaches {LISTED}"),
        (
            lambda: scenarios._listed_categories([{"kind": "finding", "category": "x"}], ["Style, naming", "Tests"]),
            'finding_categories: "Style, naming", Tests',
        ),
        (
            lambda: scenarios.expectation({"kind": "not_run", "source": "docs", "a, b": 1, "c": 1}, "review"),
            'not_run expectation does not take "a, b", c',
        ),
    ],
    ids=["no added line", "no line to judge", "always runs", "never reviews", "categories", "unknown fields"],
)
def test_a_refusal_lists_a_name_holding_the_separator_as_one(refuse: Callable[[], None], listed: str) -> None:
    with pytest.raises(scenarios.ScenarioError) as refused:
        refuse()
    assert listed in str(refused.value)


def test_an_unknown_scenario_holding_the_separator_reads_as_one_name(tmp_path: Path) -> None:
    (tmp_path / "demo" / "one").mkdir(parents=True)
    (tmp_path / "demo" / "one" / "scenario.json").write_text("{}", encoding="utf-8")
    with pytest.raises(scenarios.ScenarioError) as refused:
        scenarios.load_scenarios("demo", ["a, b", "two"], root=tmp_path)
    assert str(refused.value).startswith('no scenario "a, b", two for demo:')


@pytest.mark.parametrize(
    ("spec", "unavailable", "reason"),
    [
        (
            {"kind": "no_finding_above", "severity": "SUGGESTION"},
            [],
            'found MUST_FIX at "docs/a, b.md":3, MUST_FIX at c.md:3',
        ),
        (
            {"kind": "only_at", "path": "d.md", "lines": [1]},
            [],
            'found MUST_FIX at "docs/a, b.md":3, MUST_FIX at c.md:3',
        ),
        (
            {"kind": "no_finding_above", "severity": "SUGGESTION"},
            [SPLIT, PLAIN],
            f"the review could not read every changed file: the review's coverage lists unavailable sources {LISTED}",
        ),
    ],
    ids=["above", "elsewhere", "unavailable"],
)
def test_a_failed_expectation_lists_a_path_holding_the_separator_as_one(
    spec: dict[str, object], unavailable: list[str], reason: str
) -> None:
    found = [{"severity": "MUST_FIX", "path": path, "line": 3, "source": "docs-review"} for path in (SPLIT, PLAIN)]
    record = {"review": {"reviewers": [], "coverage": {"unavailable_sources": unavailable}}, "findings": found}
    assert scenarios.expectation(spec, "review").check(record) == reason


def test_a_finding_s_category_and_cited_path_holding_the_separator_each_read_as_one() -> None:
    spec: dict[str, object] = {"kind": "finding", "path": PLAIN, "lines": [9], "severity": "MUST_FIX"}
    spec.update({"category": "Style, naming", "cited": {"path": SPLIT, "lines": [2]}})
    raised = {"severity": "MUST_FIX", "path": PLAIN, "line": 3, "source": "docs-review", "category": "Style, naming"}
    cited = {**raised, "cited": {"path": SPLIT, "line": 2}}
    reason = scenarios.expectation(spec, "review").check({"review": {}, "findings": [cited, {**raised, "line": 4}]})
    assert str(reason).endswith(
        f'findings on {PLAIN}: MUST_FIX "Style, naming" at line 3 citing "{SPLIT}":2, '
        'MUST_FIX "Style, naming" at line 4 citing nothing'
    )


def test_a_started_skill_whose_name_holds_the_separator_reads_as_one_skill() -> None:
    record = {"requests": [{"request": "do it", "started": ["a, b", "c"]}], "models": []}
    assert scenarios.trigger_expectation("demo", "do it", True).check(record) == 'the session started "a, b", c'


def trigger_scenario(name: str) -> scenarios.Scenario:
    return scenarios.Scenario(
        skill="demo",
        name=name,
        directory=Path(name),
        mode=scenarios.TRIGGER,
        prior=None,
        expectations=(),
        requests=("do it",),
    )


def test_a_trigger_record_s_model_holding_the_separator_reads_as_one_model() -> None:
    record = {"requests": [{"request": "do it", "started": []}], "models": ["a, b", "c"]}
    problem = skill_evals_judging.trigger_record_problem(record, trigger_scenario("one"), "opus")
    assert str(problem).startswith('its sessions ran on "a, b", c, not ')


def test_a_result_row_lists_a_scenario_or_model_holding_the_separator_as_one() -> None:
    names = ["a, b", "c"]
    models = frozenset({"model, one", "two"})
    run = skill_evals_runs.Run({}, None, models, models)
    (row,) = skill_evals_results.result_rows(
        "demo",
        [trigger_scenario(name) for name in names],
        ["opus"],
        [skill_evals_judging.Outcome(name, "opus", "starts", None) for name in names],
        {(name, "opus", None): run for name in names},
        "1.0.0",
        datetime.date(2000, 1, 1),
    )
    cells = evaluation_results.cells(row) or []
    assert (cells[2], cells[8]) == ('"model, one", two', '"model, one", two')
    assert cells[7] == '"a, b" 1/1, c 1/1'
