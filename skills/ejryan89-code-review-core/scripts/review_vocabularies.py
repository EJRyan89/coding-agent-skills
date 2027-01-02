"""The closed vocabularies a review writes into its records, reports, and run state.

Each is defined once, here: its type, a `Literal` that mypy holds every value written to it against, and its members,
a tuple in the order an error naming them lists them. The records, the configuration, the pipeline, and the readers of
records import them from here. A value stays the string it names, so a record, a report, or a status line written
with one is the same text it always was. `guard_runs`, the one rule that reads two of them, stands beside them, so the
records and the pipeline that import them read the same rule.
"""

from __future__ import annotations

from typing import Literal, NamedTuple, get_args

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


class GapInstruction(NamedTuple):
    """What a reviewer's prompt says of the changed files it cannot be given whole for one kind of reason: `lead`,
    which the prompt completes with the files, and `rule`, how to review them."""

    lead: str
    rule: str


class CoverageGap(NamedTuple):
    """One reason a changed file is not reviewed in full: what a reviewer is told of the file, and the phrase the
    report gives after its name."""

    instruction: GapInstruction
    phrase: str


# A name the snapshot left out may open another file's bytes on a case-insensitive file system.
_NEVER_UNDER_SOURCE_ROOT = (
    "never read them under SOURCE_ROOT, where another file may answer for a name the snapshot left out"
)
SOURCE_LEFT_OUT = GapInstruction(
    "SOURCE_ROOT lacks the source of", f"judge them from DIFF_FILE alone, and {_NEVER_UNDER_SOURCE_ROOT}"
)
PATCH_LEFT_OUT = GapInstruction(
    "DIFF_FILE leaves out the changed lines, which GitHub gave no patch for, of",
    "SOURCE_ROOT holds each as the change leaves it, so read it there, in pages when it is long, and judge what it "
    "holds. Where one is too long to read whole, read the parts the rest of the change bears on, and say in your "
    "summary which parts you read. Where DIFF_FILE's header says a file is new, every line of it is the change; in any "
    "other, nothing you are given shows which lines changed, so raise an issue only where it bears on what this pull "
    "request does, and say in its body that the changed lines were not shown",
)
PATCH_AND_SOURCE_LEFT_OUT = GapInstruction(
    "DIFF_FILE shows only the header, and SOURCE_ROOT nothing, of",
    f"raise no finding on them, and {_NEVER_UNDER_SOURCE_ROOT}",
)
PATH_LEFT_OUT = GapInstruction(
    "No reviewer prompt can carry the path of", "raise no finding on them, since no finding can name their paths"
)

# Why a changed file is not reviewed in full, as a review's request and its record's `review.coverage` say beside it.
CoverageGapReason = Literal[
    "file-size-limit",
    "configured",
    "binary",
    "name-collision",
    "unsafe-path",
    "unextractable",
    "patch-left-out",
    "patch-and-source-left-out",
    "unsafe-prompt-path",
]
# Each reason with its instruction and its phrase, in the order a report names them; of several the snapshot gives a
# file, the first is its reason, and one about its patch or its path comes before them all. A snapshot
# exclusion with no entry here, as agent instructions have none, is reviewed from the diff alone and is no gap.
COVERAGE_GAPS: dict[CoverageGapReason, CoverageGap] = {
    "file-size-limit": CoverageGap(
        SOURCE_LEFT_OUT, "too large for the source snapshot, so reviewers saw only their diff"
    ),
    "configured": CoverageGap(
        SOURCE_LEFT_OUT, "excluded by the repository's `snapshot_exclude`, so reviewers saw only their diff"
    ),
    "binary": CoverageGap(
        SOURCE_LEFT_OUT, "binary content of no type the review knows, so reviewers saw only that they changed"
    ),
    "name-collision": CoverageGap(
        SOURCE_LEFT_OUT, "named as another file is on a case-insensitive file system, so reviewers saw only their diff"
    ),
    "unsafe-path": CoverageGap(
        SOURCE_LEFT_OUT, "named as Windows cannot hold a file, so reviewers saw only their diff"
    ),
    "unextractable": CoverageGap(
        SOURCE_LEFT_OUT, "documents whose text could not be extracted, so reviewers saw none of that text"
    ),
    "patch-left-out": CoverageGap(
        PATCH_LEFT_OUT,
        "their changed lines left out of the diff by GitHub, so reviewers were given the files without their changed "
        "lines marked",
    ),
    "patch-and-source-left-out": CoverageGap(
        PATCH_AND_SOURCE_LEFT_OUT,
        "their changed lines left out of the diff by GitHub, and the files not in the source snapshot, so reviewers "
        "saw only that they changed",
    ),
    "unsafe-prompt-path": CoverageGap(
        PATH_LEFT_OUT, "named by a path no reviewer prompt can carry safely, so no finding could name them"
    ),
}


def guard_runs(runtime: str, dispatch: str) -> bool:
    """Whether the reviewer guard holds a run's roles: only on Claude Code, to a role dispatched as a native subagent,
    one by one or by a Workflow. An inline role, the Copilot CLI host, and a Codex subagent run no guard."""
    return runtime == "claude-code" and dispatch == "subagents"
