"""The one check that a directory a repository tool is pointed at is a checkout of this repository.

tools/audit_rules.py, tools/new_skill.py, tools/outside_review.py, tools/plugin_release.py, tools/reader_outputs.py,
tools/runtime_prompts.py, tools/skill_reference.py, and tools/skill_shims.py write into the checkout they run from, and
take --root to work on another instead, as their regression suites do. A grant over one of them that ends in * covers
--root too, so each parses it with checkout_root, which refuses any other directory. A checkout holds a source.json file
and a .claude/skills directory, and neither it nor its .claude/skills or .agents/skills lies in a skills directory
ejryan89-skill-core's skill_roots names: the checkout's own skills/, or ~/.claude/skills and ~/.agents/skills, which the
deployer owns.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import file_presence
from skill_roots import skills_directory_holding
from type_check_roots import REPOSITORY_SKILLS

ROOT_HELP = (
    f"work on this checkout of the repository instead: a directory holding source.json and {REPOSITORY_SKILLS}, "
    "outside every skills directory"
)


def checkout_problem(root: Path) -> str | None:
    """Why root is not a checkout of this repository a tool may write into, or None when it is one."""
    skills = root / REPOSITORY_SKILLS
    # A marker of the wrong kind, or one a stat cannot examine, is named so, never as one the directory lacks.
    reasons = [file_presence.refusal_reason(root / "source.json"), file_presence.refusal_reason(skills, folder=True)]
    for marker, reason in zip(("source.json", REPOSITORY_SKILLS), reasons, strict=True):
        if reason not in (None, file_presence.MISSING):
            return f"{root} is not a checkout of this repository: its {marker} {reason}"
    if any(reasons):
        return (
            f"{root} is not a checkout of this repository: it needs a source.json file and a {REPOSITORY_SKILLS} "
            "directory"
        )
    for path in (root, skills, root / ".agents" / "skills"):
        holder = skills_directory_holding(path)
        if holder is not None:
            return f"{path} lies in the skills directory {holder}, so {root} is not a checkout to write into"
    return None


def checkout_root(value: str) -> Path:
    """The --root directory, for argparse's type: a usage error names why a directory is not a checkout."""
    root = Path(value)
    problem = checkout_problem(root)
    if problem is not None:
        raise argparse.ArgumentTypeError(problem)
    return root
