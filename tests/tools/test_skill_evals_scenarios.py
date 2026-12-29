"""tools/skill_evals_scenarios.py: a name holding the separator reads as one name in each line that lists names."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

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
    ],
    ids=["no added line", "no line to judge", "always runs", "never reviews", "categories"],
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
