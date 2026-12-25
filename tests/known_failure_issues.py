"""Ask GitHub whether each issue the malformed-input known failures, PENDING, or a refusal gap names is an open issue.

Usage: python -B tests/known_failure_issues.py

This is the one part of validation that reads GitHub, so it is a program of its own: it asks, through gh, whether each
issue tests/malformed_input/known_failures.json, PENDING in tests/malformed_input/readers.py, or a fault driver's
refusal_gaps in tests/malformed_input/faults_*.py, read from its source without running it, names is an open issue,
prints a FAILED line for each that is not, is a pull request, or gh cannot answer about; it asks nothing while none
names one. A list it cannot read, or a git that cannot read the checkout's origin, is a FAILED line too, never an
empty list. Its last line is `Known-failure issues: <count> not shown open.` after a
FAILED line, `Known-failure issues: all <count> named shown open.` when every issue named is open, and
`Known-failure issues: none named, so GitHub was not asked.` when no list names one. It imports
tests/validation/known_failures.py and what that imports, and none of the policy checks or suites
tests/run_validation.py runs, so the token validate.yml gives the one step that runs it reaches this program and the
modules it imports alone; tests/test_known_failure_issues.py pins the set it loads. On a pull request they are the
pull request's own, from its merge commit, so the job's read-only permissions, not this file, bound what the token may
do.

Exit status:
  0  every issue named is open, or none is named
  1  a FAILED line for an issue that is not open, is a pull request, or gh cannot answer about, for a list it cannot
     read, or for a git that cannot read the origin, or a last line FAILED <reason>
  2  a usage error: it takes no argument
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
from typing import TextIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "validation"))

import known_failures
from validation_support import REPOSITORY_ROOT


def main(argv: list[str] | None = None, *, out: TextIO | None = None) -> int:
    """Print each issue a known failure, PENDING, or a refusal gap names that GitHub does not say is open, and return 1
    when there is one; any argument is a usage error, exit 2, since it takes none."""
    argparse.ArgumentParser(description="Ask GitHub whether each known failure's issue is open.").parse_args(argv)
    out = sys.stdout if out is None else out
    problems = known_failures.open_issue_problems(REPOSITORY_ROOT)
    for problem in problems:
        print(f"FAILED {problem}", file=out)
    if problems:
        print(f"Known-failure issues: {len(problems)} not shown open.", file=out)
        return 1
    named = len({item.issue for item in known_failures.owed_issues(REPOSITORY_ROOT)})
    if named:
        print(f"Known-failure issues: all {named} named shown open.", file=out)
    else:
        print("Known-failure issues: none named, so GitHub was not asked.", file=out)
    return 0


if __name__ == "__main__":
    run_main(main)
