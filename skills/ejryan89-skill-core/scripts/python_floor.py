"""The oldest Python the repository's code runs on, and the refusal of an older one, which runs when it is imported.

ejryan89-skill-core's console module imports this module before anything else, and every entry point imports console
before anything but `__future__`, sys, pathlib, and the statement that puts ejryan89-skill-core's scripts on sys.path,
so an entry point started by an older Python refuses it here, naming the floor, rather than failing on the first
newer construct it imports. tests/validation/entry_point_floor.py holds that order, and holds this module to the
grammar of the oldest Python it refuses, to importing sys alone, and to no `|` outside an annotation, so that its own
body runs there. The deployer reads MINIMUM_PYTHON through deployer/tools.py.
"""

from __future__ import annotations

import sys

# 3.12.0 is the first 3.12 release; every 3.12 release's tarfile has the extraction filters deploy.py --at extracts a
# commit's tree with, and typing has override. The filters' known bypasses were fixed only in later 3.12 security
# releases, which python.org ships as source alone, so --at refuses a link before the filter runs rather than relying
# on one.
MINIMUM_PYTHON = (3, 12, 0)


def require(version_info: tuple[int, ...] | None = None) -> None:
    """Refuse a Python older than MINIMUM_PYTHON: write the floor and the version, its first three fields, to stderr,
    and exit 1. `version_info` defaults to the running interpreter's, read when called."""
    version = tuple(sys.version_info[:3] if version_info is None else version_info[:3])
    if version < MINIMUM_PYTHON:
        sys.stderr.write(
            f"\nERROR: Python {'.'.join(map(str, MINIMUM_PYTHON))} or newer "
            f"is required; this is Python {'.'.join(map(str, version))}.\n"
            'See "Installing the tools" in docs/installation.md.\n\n'
        )
        raise SystemExit(1)


require()
