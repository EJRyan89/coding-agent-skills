"""The grants a Claude Code session is started with, as the one value its --allowedTools takes: the one builder of
that value for tools/plugin_canary.py and tools/skill_evals_runs.py.

Claude Code splits the value at a comma or a space outside parentheses, with a backslash escaping the next character.
A grant that splitter misreads damaged only itself as a value of its own, but runs into the grants beside it once they
are joined, so grant_list refuses it by name before joining any.
"""

from __future__ import annotations

from collections.abc import Iterable


class GrantError(ValueError):
    """A grant the one --allowedTools value cannot carry whole: joined, it would run into the grants beside it."""


def grant_problem(grant: str) -> str | None:
    """What keeps Claude Code's splitter from reading `grant` back whole beside other grants, or None.

    The splitter reads a backslash as escaping the next character and a parenthesis as opening or closing a level,
    and ends a grant at a comma or a space outside every parenthesis. As a value of its own a grant it misreads
    damages only itself; joined to others, an open parenthesis or a trailing backslash swallows the grants after it,
    and a comma, a space, or an escape outside its parentheses splits it or reaches the next."""
    depth = 0
    escaped = False
    for character in grant:
        if escaped:
            escaped = False
        elif character == "\\":
            if depth == 0:
                return "has a backslash outside its parentheses"
            escaped = True
        elif character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                return "closes a parenthesis it never opened"
            depth -= 1
        elif character in ", " and depth == 0:
            return "has a comma or a space outside its parentheses"
    if escaped:
        return "ends in a backslash"
    return "leaves a parenthesis open" if depth else None


def grant_list(grants: Iterable[str]) -> str:
    """The grants as the one value Claude Code's --allowedTools takes, each joined to the next by a comma.

    Claude Code stops a launch on some lists given as several values and advises one value. It splits that value at a
    comma or a space outside parentheses only, so a grant's own spaces, quotes, and commas, all inside its
    parentheses, stay in it, as when each was a value of its own. A grant grant_problem names would run into the
    grants beside it, so it raises GrantError naming that grant, and nothing is joined."""
    joined = list(grants)
    for grant in joined:
        problem = grant_problem(grant)
        if problem is not None:
            raise GrantError(
                f"the grant {grant!r} {problem}, so joined into the one --allowedTools value it would run into the "
                "grants beside it; write it with its parentheses balanced and no comma, space, or backslash outside "
                "them"
            )
    return ",".join(joined)
