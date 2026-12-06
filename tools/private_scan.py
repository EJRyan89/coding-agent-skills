"""Scan this checkout's tracked files for the private terms kept outside every repository: the private-name scan the
release procedure runs before every tag (docs/releasing.md, "Before tagging").

Usage:
  python tools/private_scan.py [--terms <file>]

The list, `~/.coding-agent-skills/private-terms.txt` unless `--terms` names another, holds one term per line. It is
read as tools/context_probe.py reads it, through its `read_terms`: lines end at LF, CRLF, or CR, each term is taken
without the whitespace around it, and blank lines are left out. A list that is missing, anything but a regular file,
unreadable, holds a byte-order mark at its start or anywhere after it, or holds no term stops the run before git
starts, with the probe's refusal of the same list: `git grep -f` would read a mark as part of the term it sits in,
and a list with no term checks nothing, so either would pass as a clean scan.

Every file tracked in the checkout this script lies in is matched against every term as the probe matches its
profile: as a fixed string, ignoring case, and as a whole word (`git grep -i -w -F`). The terms reach git on its
stdin, never its command line, and the user's color and column settings are turned off so git's output keeps the one
shape this reads.

It prints one fact per line:

  HIT <path>:<line> <text>       a tracked line that holds a term, with its text on one line; a hit is a prompt to
                                 read the line, not a verdict
  HIT <path> binary              a tracked binary file that holds a term
  MATCHED                        after the HIT lines: some tracked file holds a term
  CLEAN                          no tracked file holds a term

Exit status:
  0  CLEAN
  1  HIT lines and MATCHED, or a last line FAILED <reason>: a list the scan refuses, a git that could not run or
     failed, or a line of git's output this cannot read
  2  a usage error
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

from console import run_main
from flat_text import flat_text, single_line
from git_client import GitClient, GitError, failure_message

from tools import context_probe
from tools.context_probe import ProbeError, read_terms

REPOSITORY = Path(__file__).resolve().parents[1]
GIT_STATUS_ALLOWED = {
    "scan": (
        "fails closed: only an exit 1 that printed nothing on stdout or stderr reads as no match, which is when git"
        " grep gives it, and any other failure, an exit 1 that printed included, is a FAILED line naming git's reason"
    ),
}
# What a missing list, or one with no term, stops: the scan, whose clean result would otherwise mean nothing.
TREE_UNSCANNED = "the tree is never scanned without its terms"
# git grep's own form of each match: no color or column whatever the user configures, each path and line number
# ended by NUL, which no path holds, and the terms from stdin.
GREP = ["grep", "--no-color", "--no-column", "-z", "-n", "-i", "-w", "-F", "-f", "-", "--", "."]
BINARY = ("Binary file ", " matches")


class ScanError(RuntimeError):
    """The scan could not finish, so it is no answer either way."""


def parser() -> argparse.ArgumentParser:
    parse = argparse.ArgumentParser(description="Scan this checkout's tracked files for the private terms.")
    parse.add_argument("--terms", type=Path, help=f"the private-term list, {context_probe.DEFAULT_TERMS} unless given")
    return parse


def hit_line(record: str) -> str:
    """The HIT line of one record of git's output, or a ScanError for one this cannot read."""
    fields = record.split("\0")
    if len(fields) == 3 and fields[1].isdigit():
        path, number, text = fields
        return f"HIT {flat_text(path)}:{number} {single_line(text).strip()}"
    if len(fields) == 1 and record.startswith(BINARY[0]) and record.endswith(BINARY[1]):
        return f"HIT {flat_text(record[len(BINARY[0]) : -len(BINARY[1])])} binary"
    raise ScanError(f"git grep printed a line this cannot read: {flat_text(record)[:200]}")


def scan(terms: Sequence[str], repository: Path, client: GitClient) -> list[str]:
    """The HIT line of each tracked line of `repository` that holds a term, in git's order, or none."""
    patterns = "".join(f"{term}\n" for term in terms).encode("utf-8")
    try:
        result = client.run(GREP, directory=repository, input_bytes=patterns)
    except GitError as error:
        raise ScanError(f"git grep failed: {flat_text(str(error))}") from None
    if result.returncode == 1 and not result.stdout and not result.stderr.strip():
        return []
    if result.returncode != 0:
        raise ScanError(f"git grep failed: {flat_text(failure_message(GREP, result))}")
    return [hit_line(record) for record in result.stdout.split("\n") if record]


def report(arguments: argparse.Namespace, repository: Path, client: GitClient) -> tuple[list[str], int]:
    """The lines the scan prints and its exit status."""
    try:
        terms = read_terms((arguments.terms or context_probe.DEFAULT_TERMS).expanduser(), TREE_UNSCANNED)
        hits = scan(terms, repository, client)
    except (ProbeError, ScanError) as error:
        return [f"FAILED {flat_text(str(error))}"], 1
    return [*hits, "MATCHED" if hits else "CLEAN"], 1 if hits else 0


def main(arguments: list[str] | None = None, repository: Path = REPOSITORY, client: GitClient | None = None) -> int:
    output, status = report(parser().parse_args(arguments), repository, client or GitClient())
    for line in output:
        print(line, flush=True)
    return status


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="replace")
