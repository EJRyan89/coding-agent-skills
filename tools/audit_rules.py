"""Keep ejryan89-code-review-core's copy of audit-skill's judgment rules in step with audit-skill.

Usage:
  python tools/audit_rules.py           report every missing or stale copy, each on a STALE <file> line
  python tools/audit_rules.py --write   copy each missing or stale file from audit-skill, byte for byte

review-prs' skill-audit reviewer judges what audit-skill measured by audit-skill's own rules. The reviewer guard lets a
reviewer read only its run and ejryan89-code-review-core's references folder, so core ships a copy of the rules, under
references/skill-audit/, that the reviewer's prompt names. audit-skill's files are the source and the copies hold
the same bytes, so no transform stands between them. Neither holds a note about the copy, since each audit or
skill-audit reviewer that reads the file would read the note too: a STALE line names the source to edit instead. This
is the one writer of those copies: validation compares each with its source and fails while one differs.

--root DIR works on another checkout of this repository, as the regression suite does. It refuses, as a usage error,
a directory that does not hold source.json and .claude/skills, or that lies in a skills directory the deployer owns.
A file it cannot read or write ends the run with a FAILED line. --write writes each copy through a synced copy beside
it, so a link at a copy's path is replaced, never written through, and it refuses with a FAILED line, writing nothing, a
link at a folder on the way to a copy, which would put the copies wherever it leads.

Exit status:
  0  every copy is current, or --write wrote them
  1  a STALE line for a missing source, or a missing or stale copy
  2  a usage error, or a FAILED line when a file cannot be read or written, after a WROTE line for each copy already
     written
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
from collections.abc import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
from file_presence import is_present

from tools.checkout import ROOT_HELP, checkout_root
from tools.stale_lines import report

DUPLICATION_ALLOWED = {
    "WRITE_COMMAND": (
        ".claude/skills/change-skill/scripts/change_skill.py names it among what a change owes, and runs without "
        "the deployer, which this module imports"
    ),
}

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
WRITE_COMMAND = "python tools/audit_rules.py --write"
# Each of audit-skill's rule files, and where core keeps its copy: beside each other, so the rules' "beside this file"
# holds in both places.
COPIES = {
    "skills/audit-skill/references/judgment.md": (
        "skills/ejryan89-code-review-core/references/skill-audit/judgment.md"
    ),
    "skills/audit-skill/references/delegation-and-model.md": (
        "skills/ejryan89-code-review-core/references/skill-audit/delegation-and-model.md"
    ),
}


def _at(root: Path, relative: str) -> Path:
    return root.joinpath(*PurePosixPath(relative).parts)


def problems(root: Path) -> list[str]:
    """Each source audit-skill lacks, and each copy that is missing or holds other bytes than its source. A file a stat
    cannot examine, or one of the wrong kind, raises OSError, ending the run as FAILED, never read as missing."""
    found = []
    for source, copy in COPIES.items():
        if not is_present(_at(root, source)):
            found.append(f"{source} is missing, so {copy} has nothing to copy")
        elif not is_present(_at(root, copy)):
            found.append(f"{copy} is missing; run {WRITE_COMMAND}")
        elif _at(root, copy).read_bytes() != _at(root, source).read_bytes():
            found.append(f"{copy} differs from {source}; edit {source}, not the copy, then run {WRITE_COMMAND}")
    return found


def write(root: Path) -> Iterator[str]:
    """Copy each source whose copy is missing or stale, byte for byte, yielding the copy once it is written, so nothing
    is written until the caller iterates. A source audit-skill lacks is left for `problems` to report. Each copy
    replaces what is at its path, so a link there, to a file or to nothing, is replaced rather than written through. A
    copy found to be one that cannot be replaced, one with a link at a folder on the way included, raises OSError
    before anything is written, and a write that fails itself raises it after the copies yielded."""
    # A copy is written beside the others in its folder, so a link at a folder on the way to any of them is refused
    # before any is written, a current one's included.
    for copy in COPIES.values():
        atomic_file.refuse_linked_folders(root, PurePosixPath(copy))
    stale: dict[str, bytes] = {}
    for source, copy in COPIES.items():
        source_path, copy_path = _at(root, source), _at(root, copy)
        if not is_present(source_path):
            continue
        data = source_path.read_bytes()
        if is_present(copy_path) and copy_path.read_bytes() == data:
            continue
        stale[copy] = data
    for copy in stale:
        atomic_file.refuse_unreplaceable(root, PurePosixPath(copy))
    for copy, data in stale.items():
        atomic_file.replace_tracked(root, PurePosixPath(copy), data)
        yield copy


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--write", action="store_true", help="copy each missing or stale file from audit-skill")
    parser.add_argument("--root", type=checkout_root, default=REPOSITORY_ROOT, metavar="DIR", help=ROOT_HELP)
    arguments = parser.parse_args(argv)
    try:
        for copy in write(arguments.root) if arguments.write else ():
            print(f"WROTE {copy}")
        found = problems(arguments.root)
    except OSError as exc:
        print(f"FAILED {exc}", file=sys.stderr)
        return 2
    return report(found)


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
