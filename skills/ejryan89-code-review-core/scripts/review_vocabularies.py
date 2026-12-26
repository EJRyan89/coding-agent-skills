"""The closed vocabularies a review writes into its records, reports, and run state.

Each is defined once, here: its type, a `Literal` that mypy holds every value written to it against, and its members,
a tuple in the order an error naming them lists them. The records, the configuration, the pipeline, and the readers of
records import them from here. A value stays the string it names, so a record, a report, or a status line written
with one is the same text it always was. `guard_runs`, the one rule that reads two of them, stands beside them, so the
records and the pipeline that import them read the same rule.
"""

from __future__ import annotations

from typing import Literal, get_args

# How much a finding matters, most severe first.
Severity = Literal["MUST_FIX", "SHOULD_FIX", "SUGGESTION"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)
# Each severity's rank: a report orders findings by it, and a repeat needs a target at least as severe.
SEVERITY_RANK: dict[Severity, int] = {"SUGGESTION": 1, "SHOULD_FIX": 2, "MUST_FIX": 3}
# Each severity and the title of its section in a report, most severe first, which a legacy report counts it under.
SEVERITY_SECTIONS: tuple[tuple[Severity, str], ...] = (
    ("MUST_FIX", "MUST FIX"),
    ("SHOULD_FIX", "SHOULD FIX"),
    ("SUGGESTION", "SUGGESTIONS"),
)

# What a review concludes: changes requested by the findings its verdict counts that no flag sets aside, else incomplete
# when changed source could not be reviewed in full, else approved with flagged when the findings flags set aside would
# have requested changes, else approved. Approved with flagged is never a plain approval: it says findings were set
# aside.
Verdict = Literal["APPROVED", "APPROVED_WITH_FLAGGED", "CHANGES_REQUESTED", "INCOMPLETE"]
VERDICTS: tuple[Verdict, ...] = get_args(Verdict)
# The flag-review-finding categories that say a finding is wrong, so a flag of one, tied to the finding through the
# ledger, sets it aside from the verdict. Matched exactly: any other category, `over-rated` among them, since that
# finding still stands at a lower severity, leaves the finding counting.
SET_ASIDE_CATEGORIES: frozenset[str] = frozenset({"false-positive", "incorrect-claim"})

# How a review judged a prior finding or a review comment.
Disposition = Literal["addressed", "partially_addressed", "still_present", "superseded", "unable_to_verify"]
DISPOSITIONS: tuple[Disposition, ...] = get_args(Disposition)
# The dispositions that leave a finding open.
OPEN_DISPOSITIONS: frozenset[Disposition] = frozenset({"still_present", "partially_addressed"})
# Which of several reviewers' dispositions of one finding counts: the first here that any gave. One that leaves it open
# comes first, since a wrong close hides a live defect, and one that could not tell last.
DISPOSITION_PRECEDENCE: tuple[Disposition, ...] = (
    "still_present",
    "partially_addressed",
    "addressed",
    "superseded",
    "unable_to_verify",
)
# Where a finding ledger entry stands, and the state each disposition leaves it in.
LedgerState = Literal["open", "closed", "unverified"]
LEDGER_STATE_NAMES: tuple[LedgerState, ...] = get_args(LedgerState)
LEDGER_STATES: dict[Disposition, LedgerState] = {
    "still_present": "open",
    "partially_addressed": "open",
    "addressed": "closed",
    "superseded": "closed",
    "unable_to_verify": "unverified",
}

# How a review's reviewer roles were worked, as its record's `review.dispatch` says: as native subagents (or by a Claude
# Code Workflow), by the bounded Copilot CLI host, or inline by the orchestrating session itself, one role at a time.
DispatchMode = Literal["subagents", "copilot-host", "inline"]
DISPATCH_MODES: tuple[DispatchMode, ...] = get_args(DispatchMode)

# The runtime that started a review's reviewers, as its run state and its record's `review.runtime` say: the
# configuration's `runtime` resolved, never `auto`.
Runtime = Literal["claude-code", "codex", "copilot-cli"]
RUNTIMES: tuple[Runtime, ...] = get_args(Runtime)


def guard_runs(runtime: str, dispatch: str) -> bool:
    """Whether the reviewer guard holds a run's roles: only on Claude Code, to a role dispatched as a native subagent,
    one by one or by a Workflow. An inline role, the Copilot CLI host, and a Codex subagent run no guard."""
    return runtime == "claude-code" and dispatch == "subagents"
