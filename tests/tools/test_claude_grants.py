"""tools/claude_grants.py: the one --allowedTools value a Claude Code session's grants are joined into."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools import claude_grants


def test_a_sessions_grants_are_one_value_joined_by_commas_each_grant_whole() -> None:
    # Claude Code splits an --allowedTools value at a comma or a space outside parentheses only, so a grant's own
    # spaces, quotes, and commas, inside its parentheses, stay in it.
    grants = ['Bash(python -B "C:/a, b/review_pipeline.py" validate-result --run *)', "Read", "Agent"]
    assert claude_grants.grant_list(grants) == (
        'Bash(python -B "C:/a, b/review_pipeline.py" validate-result --run *),Read,Agent'
    )
    assert claude_grants.grant_list(["Read"]) == "Read"
    # A backslash or a parenthesis inside a grant's parentheses that its splitter reads back whole stays.
    assert claude_grants.grant_list([r"Bash(echo \) done)", "Read"]) == r"Bash(echo \) done),Read"
    windows = r'Bash(python -B "C:\a b\scripts\review_pipeline.py" validate-result --run *)'
    assert claude_grants.grant_list([windows, "Agent"]) == f"{windows},Agent"


# As a value of its own, each of these damaged only itself; joined, it would swallow or split what follows.
REFUSED = {
    "Bash(python -B script.py": "leaves a parenthesis open",
    "Bash(echo done))": "closes a parenthesis it never opened",
    "Read)": "closes a parenthesis it never opened",
    "Bash(echo done\\": "ends in a backslash",
    "Bash(echo \\)": "leaves a parenthesis open",
    "Re\\ad": "has a backslash outside its parentheses",
    "Read Write": "has a comma or a space outside its parentheses",
    "Read,Write": "has a comma or a space outside its parentheses",
}


@pytest.mark.parametrize(("grant", "problem"), REFUSED.items())
def test_a_grant_the_one_value_would_run_into_the_next_is_refused_by_name_before_any_join(
    grant: str, problem: str
) -> None:
    with pytest.raises(claude_grants.GrantError) as raised:
        claude_grants.grant_list(["Agent", grant, "Read"])
    assert str(raised.value) == (
        f"the grant {grant!r} {problem}, so joined into the one --allowedTools value it would run into the grants "
        "beside it; write it with its parentheses balanced and no comma, space, or backslash outside them"
    )
